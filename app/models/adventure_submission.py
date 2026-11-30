"""An adventure offered to the adventure database (#559): what its creator tells us, for the team to read.

Sent from the public Adventure database page (/adventures/) by a signed-in user; the team reads them at
/adventures/submissions (users named in ADMIN_USERNAMES) and marks each as read.
"""
from datetime import datetime, timezone

from .globals import db

LICENSES = ('cc-by', 'cc-by-sa', 'cc0', 'other-open', 'commercial')
PRICING = ('free', 'paid')
STATUSES = ('new', 'read')


class AdventureSubmission(db.Model):
    __tablename__ = 'adventure_submissions'

    id = db.Column(db.Integer, primary_key=True)
    # Kept when the account is deleted: the creator also gave a contact address.
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(200), nullable=False)
    contact = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default='')
    license = db.Column(db.String(20), nullable=False)
    pricing = db.Column(db.String(10), nullable=False, default='free')
    link = db.Column(db.String(500), nullable=False)
    notes = db.Column(db.Text, nullable=False, default='')
    status = db.Column(db.String(10), nullable=False, default='new', server_default='new')
    created_at = db.Column(db.DateTime, nullable=False,
                           default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
