# ================================================ #
# @Author: Fantasy_Silence                         #
# @Time: 2026-12-22                                #
# @IDE: Visual Studio Code & PyCharm               #
# @Python: 3.12.7                                  #
# ================================================ #
# @Description: SQLite 任务账本：预留、结算与异常恢复 #
# ================================================ #

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from domain import (
    ChannelKind,
    LedgerInvariantError,
    StopReason,
    TaskRecord,
    TaskSpec,
    TaskStatus,
)


class TaskStoreError(RuntimeError):
    """任务存储层的基础异常。"""

    pass


class TaskNotFoundError(TaskStoreError, LookupError):
    pass


class ReservationError(TaskStoreError):
    """预留额度违反状态或范围约束。"""

    pass


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()


class TaskStore:
    def __init__(self, db_path: str | Path) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        # 每次操作单独开连接，任务线程、界面线程和测试之间互不共享连接。
        conn = sqlite3.connect(str(self._path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        # FULL 同步保证异常退出时已提交的账本尽量不丢失。
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            # WAL 允许读写并发；任务线程写入时界面仍可读取。
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    -- sent_count 是已确认的实际发送量；reserved_upto 是崩溃时要保守扣除的上限。
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    total_count INTEGER NOT NULL CHECK (total_count > 0),
                    interval_ms INTEGER NOT NULL CHECK (interval_ms > 0),
                    helper_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    sent_count INTEGER NOT NULL DEFAULT 0,
                    reserved_upto INTEGER NOT NULL DEFAULT 0,
                    conservative_deduction INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT,
                    stop_reason TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_sends (
                    -- 仅用于界面查看“今日已发送”，不设每日硬上限。
                    day TEXT PRIMARY KEY,
                    count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
            conn.commit()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> TaskRecord:
        # 把数据库行还原为不可变领域对象，非法枚举值直接报错。
        try:
            channel = ChannelKind(row["channel"])
        except ValueError as exc:
            raise TaskStoreError(f"未知通道: {row['channel']}") from exc
        try:
            status = TaskStatus(row["status"])
        except ValueError as exc:
            raise TaskStoreError(f"未知任务状态: {row['status']}") from exc
        spec = TaskSpec(
            total_count=int(row["total_count"]),
            interval_ms=int(row["interval_ms"]),
            channel=channel,
            helper_key=str(row["helper_key"]),
        )
        return TaskRecord(
            id=int(row["id"]),
            spec=spec,
            status=status,
            sent_count=int(row["sent_count"]),
            reserved_upto=int(row["reserved_upto"]),
            conservative_deduction=int(row["conservative_deduction"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            finished_at=row["finished_at"],
            stop_reason=row["stop_reason"],
        )

    def create_task(self, spec: TaskSpec, status: TaskStatus = TaskStatus.COUNTDOWN) -> TaskRecord:
        # 新任务默认处于倒计时；发送量、预留和保守扣除均从 0 开始。
        now = _now_iso()
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO tasks (
                        channel, total_count, interval_ms, helper_key, status,
                        sent_count, reserved_upto, conservative_deduction,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?, ?)
                    """,
                    (
                        spec.channel.value,
                        spec.total_count,
                        spec.interval_ms,
                        spec.helper_key,
                        status.value,
                        now,
                        now,
                    ),
                )
                task_id = cursor.lastrowid
        if task_id is None:
            raise TaskStoreError("插入任务失败")
        return self.get_task(int(task_id))

    def get_task(self, task_id: int) -> TaskRecord:
        # 找不到任务时抛出明确的 TaskNotFoundError。
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        return self._row_to_record(row)

    def latest_resumable_task(self) -> TaskRecord | None:
        # 恢复时只关心最近的一条未终态任务记录。
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM tasks
                WHERE status IN ('paused', 'countdown', 'running')
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row)

    def list_tasks(self, limit: int = 50) -> list[TaskRecord]:
        # 按编号倒序返回历史记录，供排查和后续扩展使用。
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def update_status(
        self,
        task_id: int,
        status: TaskStatus,
        stop_reason: str | None = None,
    ) -> None:
        # 状态更新与时间戳一起写入；终态时记录结束时间。
        now = _now_iso()
        finished_at = now if status.is_terminal else None
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?, stop_reason = ?, updated_at = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    (status.value, stop_reason, now, finished_at, task_id),
                )
        if cursor.rowcount == 0:
            raise TaskNotFoundError(f"任务不存在: {task_id}")

    def reserve(self, task_id: int, reserved_upto: int) -> None:
        """登记本批可用额度；只允许运行中的任务，且额度不得回退或超过总量。"""
        if reserved_upto < 0:
            raise ReservationError("预留额度不能为负数")
        now = _now_iso()
        with closing(self._connect()) as conn:
            # BEGIN IMMEDIATE 提前取得写锁，避免并发预留互相覆盖。
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT status, sent_count, reserved_upto, total_count FROM tasks WHERE id = ?",
                    (task_id,),
                ).fetchone()
                if row is None:
                    raise TaskNotFoundError(f"任务不存在: {task_id}")
                if row["status"] != TaskStatus.RUNNING.value:
                    raise ReservationError("任务不在运行状态，不能预留额度")
                if reserved_upto > int(row["total_count"]):
                    raise ReservationError("预留额度不能超过总次数")
                if reserved_upto < int(row["sent_count"]):
                    raise ReservationError("预留额度不能小于已确认发送数")
                if reserved_upto < int(row["reserved_upto"]):
                    # 额度只能向前推进，不能把已经承诺的发送范围缩回去。
                    raise ReservationError("预留额度不能回退")
                conn.execute(
                    "UPDATE tasks SET reserved_upto = ?, updated_at = ? WHERE id = ?",
                    (reserved_upto, now, task_id),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def settle(
        self,
        task_id: int,
        sent_count: int,
        *,
        status: TaskStatus,
        stop_reason: str | None = None,
        day: str | None = None,
    ) -> int:
        """按实际发送量结算，返回本次新增的发送数。"""
        if sent_count < 0:
            raise LedgerInvariantError("发送数不能为负数")
        day = day or _today()
        now = _now_iso()
        with closing(self._connect()) as conn:
            # 任务状态、实际发送数和每日统计在同一个事务中提交。
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if row is None:
                    raise TaskNotFoundError(f"任务不存在: {task_id}")
                old_status = TaskStatus(row["status"])
                old_sent = int(row["sent_count"])
                total = int(row["total_count"])
                if old_status.is_terminal:
                    raise TaskStoreError("任务已结束，不能再次结算")
                if sent_count < old_sent:
                    raise LedgerInvariantError("结算数量不能小于已确认发送数")
                if sent_count > total:
                    raise LedgerInvariantError("结算数量不能超过总次数")
                delta = sent_count - old_sent
                finished_at = now if status.is_terminal else None
                conn.execute(
                    """
                    UPDATE tasks
                    SET sent_count = ?, reserved_upto = ?, status = ?,
                        stop_reason = ?, updated_at = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    (
                        sent_count,
                        sent_count,
                        status.value,
                        stop_reason,
                        now,
                        finished_at,
                        task_id,
                    ),
                )
                if delta > 0:
                    # 只有新增的实际发送量计入当天统计，conservative deduction 不计入。
                    conn.execute(
                        """
                        INSERT INTO daily_sends (day, count) VALUES (?, ?)
                        ON CONFLICT(day) DO UPDATE SET count = count + excluded.count
                        """,
                        (day, delta),
                    )
                conn.commit()
                return delta
            except Exception:
                conn.rollback()
                raise

    def recover_interrupted(self) -> list[TaskRecord]:
        """把上次未正常收尾的任务恢复为暂停，并保守扣除已登记额度。

        已登记但尚未确认的额度按“已经用过”处理，宁可少补，不会多补。
        """
        now = _now_iso()
        with closing(self._connect()) as conn:
            # 恢复过程整体串行化，避免同一任务被多个启动流程重复扣除。
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status IN ('running', 'countdown', 'paused')"
                ).fetchall()
                for row in rows:
                    status = TaskStatus(row["status"])
                    sent = int(row["sent_count"])
                    reserved = int(row["reserved_upto"])
                    baseline = max(sent, reserved)
                    # 已登记但未确认的额度按已使用处理，宁少补不多补。
                    deduction = baseline - sent
                    reason = row["stop_reason"]
                    if status in (TaskStatus.RUNNING, TaskStatus.COUNTDOWN) or deduction > 0:
                        reason = StopReason.RESTORED.value
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = ?, sent_count = ?, reserved_upto = ?,
                            conservative_deduction = conservative_deduction + ?,
                            stop_reason = ?, updated_at = ?, finished_at = NULL
                        WHERE id = ?
                        """,
                        (
                            TaskStatus.PAUSED.value,
                            baseline,
                            baseline,
                            deduction,
                            reason,
                            now,
                            int(row["id"]),
                        ),
                    )
                conn.commit()
                ids = [int(row["id"]) for row in rows]
            except Exception:
                conn.rollback()
                raise
        return [self.get_task(task_id) for task_id in ids]

    def today_sent(self, day: str | None = None) -> int:
        # 按本地日期读取工具当天已确认的发送量。
        day = day or _today()
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT count FROM daily_sends WHERE day = ?", (day,)).fetchone()
        return int(row["count"]) if row is not None else 0

    def close(self) -> None:
        """当前实现按操作开连接，无需显式关闭。"""
        return None


__all__ = [
    "TaskStore",
    "TaskStoreError",
    "TaskNotFoundError",
    "ReservationError",
    "LedgerInvariantError",
]
