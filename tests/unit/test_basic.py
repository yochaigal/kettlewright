"""Basic smoke tests to verify the test setup works."""

import pytest


def test_app_creation(app):
    """Test that the Flask app can be created."""
    assert app is not None
    assert app.config['TESTING'] is True


def test_app_context(app_context):
    """Test that app context is working."""
    from flask import current_app

    assert current_app is not None


def test_client_access(app_with_babel):
    """Test that test client can access a simple endpoint."""
    response = app_with_babel.test_client().get('/')
    # The home page is public: it names the app, says what it does and links the legal pages.
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert '<h1>Kettlewright</h1>' in html and 'Cairn' in html
    assert 'href="/privacy"' in html and 'href="/terms"' in html
