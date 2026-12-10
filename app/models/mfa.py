"""One expiring, single-use challenge per account (a code by email, or from an authenticator app), and the
computers a user trusts to skip it (#583)."""

from .globals import db


class MFAChallenge(db.Model):
    __tablename__ = 'mfa_challenges'
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    nonce = db.Column(db.String(64), nullable=False, unique=True)
    code_hash = db.Column(db.String(64), nullable=False)
    binding = db.Column(db.String(64), nullable=False)
    purpose = db.Column(db.String(10), nullable=False)
    expires = db.Column(db.Integer, nullable=False)
    sent_at = db.Column(db.Integer, nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    user = db.relationship('User', backref=db.backref('mfa_challenges', cascade='all, delete-orphan'))


class TrustedDevice(db.Model):
    """A browser where its user chose "Trust this computer": signing in there skips the code until it expires.
    Only the hash of the browser's cookie is kept; a changed password, email or verification setting ends it."""

    __tablename__ = 'trusted_devices'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    binding = db.Column(db.String(64), nullable=False)
    created = db.Column(db.Integer, nullable=False)
    expires = db.Column(db.Integer, nullable=False)
    user = db.relationship('User', backref=db.backref('trusted_devices', cascade='all, delete-orphan'))
