"""Choosing a language and a form's Reset lead back to a page of this site, and only of this site."""

import pytest


def test_the_language_goes_back_to_the_page_it_was_chosen_on(client):
    page = {'Referer': 'https://kettlewright.example/tools?tab=dice'}
    response = client.get('/select-language?lang=es', headers=page)
    assert response.headers['HX-Redirect'] == '/tools?tab=dice'
    assert client.get_cookie('kw_lang').value == 'es'


@pytest.mark.parametrize(
    'referer', [None, '', 'https://kettlewright.example', 'https://x.example//evil.example/', 'http://[']
)
def test_without_a_usable_page_the_language_goes_to_the_home_page(client, referer):
    response = client.get('/select-language?lang=es', headers={} if referer is None else {'Referer': referer})
    assert response.status_code == 200 and response.headers['HX-Redirect'] == '/'
    assert client.get_cookie('kw_lang').value == 'es'


def test_a_language_the_site_does_not_have_is_not_kept(client):
    client.get('/select-language?lang=xx')
    assert client.get_cookie('kw_lang') is None


def test_reset_reopens_the_form_with_its_party(client):
    response = client.get('/reload-page?link=/new_character/%3Fparty%3Dabc')
    assert response.headers['HX-Redirect'] == '/new_character/?party=abc'


@pytest.mark.parametrize(
    'link', ['?link=https://evil.example/', '?link=//evil.example', '?link=javascript:alert(1)', '']
)
def test_reset_never_leaves_the_site(client, link):
    assert client.get('/reload-page' + link).headers['HX-Redirect'] == '/'
