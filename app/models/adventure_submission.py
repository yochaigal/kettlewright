"""An adventure offered to the adventure database (#559): what its creator tells us, for the team to read.

Sent from the public Adventure database page (/adventures/) by a signed-in user; the team reads them at
/adventures/submissions (users named in ADMIN_USERNAMES) and marks each as read.
"""

from datetime import datetime, timezone

from sqlalchemy.orm import Mapped, mapped_column

from .globals import Model, db

LICENSES = ('cc-by', 'cc-by-sa', 'cc0', 'other-open', 'commercial')
PRICING = ('free', 'paid')
STATUSES = ('new', 'read')


class AdventureSubmission(Model):
    __tablename__ = 'adventure_submissions'

    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    # Kept when the account is deleted: the creator also gave a contact address.
    user_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(db.String(200), nullable=False)
    author: Mapped[str] = mapped_column(db.String(200), nullable=False)
    contact: Mapped[str] = mapped_column(db.String(200), nullable=False)
    description: Mapped[str] = mapped_column(db.Text, nullable=False, default='')
    license: Mapped[str] = mapped_column(db.String(20), nullable=False)
    pricing: Mapped[str] = mapped_column(db.String(10), nullable=False, default='free')
    link: Mapped[str] = mapped_column(db.String(500), nullable=False)
    notes: Mapped[str] = mapped_column(db.Text, nullable=False, default='')
    status: Mapped[str] = mapped_column(db.String(10), nullable=False, default='new', server_default='new')
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
