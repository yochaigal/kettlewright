from sqlalchemy.sql import func
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer as Serializer
from flask import current_app
import sys
import json
from .globals import db


class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_login = db.Column(db.DateTime(timezone=True), default=func.now())
    email = db.Column(db.String(100), unique=True)
    password_hash = db.Column(db.String(100))
    username = db.Column(db.String(1000), unique=True)
    mfa_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # An authenticator app's key (#583), encrypted (app/lib/mfa.py); NULL means codes come by email.
    totp_secret = db.Column(db.String(200), nullable=True)
    # The last app code's time step used, so a code can't sign in twice.
    totp_last_step = db.Column(db.Integer, nullable=True)
    # The Google account linked for "Sign in with Google": its stable id (`sub`), and its email to show.
    google_sub = db.Column(db.String(255), unique=True, nullable=True)
    google_email = db.Column(db.String(255), nullable=True)
    confirmed = db.Column(db.Boolean, default=False)
    characters = db.relationship('Character', backref='character_owner', cascade='all, delete-orphan')
    parties = db.relationship('Party', backref='party_owner', cascade='all, delete-orphan')
    discord_account = db.relationship('DiscordAccount', uselist=False, cascade='all, delete-orphan')
    discord_selections = db.relationship('DiscordSelection', cascade='all, delete-orphan')
    discord_channels = db.relationship('DiscordChannel', cascade='all, delete-orphan')

    @property
    def password(self):
        raise AttributeError('password is not a readable attribute')

    @password.setter
    def password(self, password):
        self.password_hash = generate_password_hash(password, method='scrypt')

    def verify_password(self, password):
        return check_password_hash(self.password_hash, password)

    def generate_confirmation_token(self):
        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'confirm': self.id})

    def generate_reset_token(self):
        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'reset': self.id})

    @staticmethod
    def reset_password(token, new_password):
        s = Serializer(current_app.config['SECRET_KEY'])
        try:
            data = s.loads(token.encode('utf-8'))
        except:
            return False
        user = db.session.get(User, data["reset"]) if isinstance(data, dict) and data.get("reset") is not None else None
        if user is None:
            return False
        user.password = new_password
        db.session.add(user)
        return True

    @staticmethod
    def confirm_email(token):
        s = Serializer(current_app.config['SECRET_KEY'])
        try:
            data = s.loads(token, max_age=3600)
            print(data.get('confirm'), file=sys.stdout)
            return data.get('confirm')
        except:
            return False

    def __repr__(self):
        return f'<User {self.username}>'
