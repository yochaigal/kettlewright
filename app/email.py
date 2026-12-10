from flask import Flask, render_template, current_app
from flask_mail import Message
from app import mail
from threading import Thread
from typing import Any, cast


def send_async_email(app: Flask, msg: Message) -> None:
    with app.app_context():
        mail.send(msg)


def send_email(to: str, subject: str, template: str, synchronous: bool = False, **kwargs: Any) -> Thread | None:
    app = cast(Any, current_app)._get_current_object()
    msg = Message(subject, sender=current_app.config['MAIL_USERNAME'], recipients=[to])
    msg.body = render_template(template + '.txt', **kwargs)
    msg.html = render_template(template + '.html', **kwargs)
    if synchronous:
        mail.send(msg)
        return None
    thr = Thread(target=send_async_email, args=[app, msg])
    thr.start()
    return thr
