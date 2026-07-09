"""周总结仓储（v0.9）：weekly_reviews 表的读写。

同一周（week_start, week_end）唯一，保存即“有则更新、无则插入”。
"""
from __future__ import annotations

from datetime import date, datetime

from app.database.connection import Database
from app.models.weekly_review import WeeklyReview

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return datetime.strptime(value, _DATETIME_FORMAT) if value else None


def _row_to_review(row) -> WeeklyReview:
    return WeeklyReview(
        id=int(row["id"]),
        week_start=date.fromisoformat(row["week_start"]),
        week_end=date.fromisoformat(row["week_end"]),
        summary_text=row["summary_text"] or "",
        wins_text=row["wins_text"] or "",
        problems_text=row["problems_text"] or "",
        next_week_text=row["next_week_text"] or "",
        snapshot_json=row["snapshot_json"],
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
    )


class WeeklyReviewRepository:
    def __init__(self, db: Database):
        self._db = db

    def get_by_week(
        self, week_start: date, week_end: date
    ) -> WeeklyReview | None:
        row = self._db.query_one(
            "SELECT * FROM weekly_reviews"
            " WHERE week_start = ? AND week_end = ?",
            (week_start.isoformat(), week_end.isoformat()),
        )
        return _row_to_review(row) if row is not None else None

    def save(self, review: WeeklyReview, now: datetime) -> WeeklyReview:
        """按周 upsert：已有记录则更新文字与快照，保留 created_at。"""
        existing = self.get_by_week(review.week_start, review.week_end)
        with self._db.transaction() as conn:
            if existing is None:
                cursor = conn.execute(
                    """
                    INSERT INTO weekly_reviews (
                        week_start, week_end, summary_text, wins_text,
                        problems_text, next_week_text, snapshot_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review.week_start.isoformat(),
                        review.week_end.isoformat(),
                        review.summary_text,
                        review.wins_text,
                        review.problems_text,
                        review.next_week_text,
                        review.snapshot_json,
                        _dt_to_str(now),
                        _dt_to_str(now),
                    ),
                )
                review.id = cursor.lastrowid
                review.created_at = now
            else:
                conn.execute(
                    """
                    UPDATE weekly_reviews SET
                        summary_text = ?, wins_text = ?, problems_text = ?,
                        next_week_text = ?, snapshot_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        review.summary_text,
                        review.wins_text,
                        review.problems_text,
                        review.next_week_text,
                        review.snapshot_json,
                        _dt_to_str(now),
                        existing.id,
                    ),
                )
                review.id = existing.id
                review.created_at = existing.created_at
            review.updated_at = now
        return review
