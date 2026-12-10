"""A campaign's jobs (#465): West Marches missions the Warden posts and a party takes.

A job belongs to one of the campaign's modules, as its articles do (a module may bring jobs: type: Jobs files). Its
quest-giver and destination are articles of the campaign; taking the job shows them to the party. Its status runs
draft (the Warden's alone) → posted (on every party's board) → taken (by one party) → done or failed.
"""

from .globals import db

STATUSES = ('draft', 'posted', 'taken', 'done', 'failed')


class Job(db.Model):
    __tablename__ = 'jobs'
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id', ondelete='CASCADE'), nullable=False, index=True)
    module_id = db.Column(db.Integer, db.ForeignKey('modules.id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    pay = db.Column(db.String(200), nullable=False, default='', server_default='')
    details = db.Column(db.Text, nullable=False, default='', server_default='')
    travel = db.Column(db.String(500), nullable=False, default='', server_default='')
    giver_id = db.Column(db.Integer, db.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True)
    destination_id = db.Column(db.Integer, db.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True)
    status = db.Column(db.String(10), nullable=False, default='draft', server_default='draft')
    party_id = db.Column(db.Integer, db.ForeignKey('parties.id', ondelete='SET NULL'), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now())

    campaign = db.relationship('Campaign')
    module = db.relationship('Module', backref=db.backref('jobs', cascade='all, delete-orphan', order_by='Job.id'))
    giver = db.relationship('ContentEntry', foreign_keys=[giver_id])
    destination = db.relationship('ContentEntry', foreign_keys=[destination_id])
    party = db.relationship('Party')
