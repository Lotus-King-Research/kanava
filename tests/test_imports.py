import httpx
import pytest

from kanava.errors import KanavaError
from kanava.imports import extract_lotsawa, fetch_lotsawa, lotsawa_url

URL = "https://www.lotsawahouse.org/bo/tibetan-masters/example"
HTML = (
    '<div id="content"><h1>Title</h1><nav>Not source</nav><div class="TibetanVerse MDFile"><h2>མགོ།</'
    'h2>\n<p>བོད་ <em>ཡིག</em><br>།<sup>1</sup></p><div class="footnotes" id="fn1">Research note</div></div></'
    'div>'
)


def test_extraction_retains_html_blocks_and_notes_separately():
    result = extract_lotsawa(HTML.encode(), URL, URL)
    assert result.raw == HTML.encode()
    assert result.text == "མགོ།\n\nབོད་ ཡིག\n།1"
    assert result.notes[0]["text"] == "Research note"
    assert result.title == "Title"
    assert result.extraction["blocks"][1]["source_start"] == 6


@pytest.mark.parametrize(
    "url",
    [
        "http://www.lotsawahouse.org/bo/x",
        "https://evil.test/bo/x",
        "https://lotsawahouse.org.evil.test/bo/x",
        "https://www.lotsawahouse.org/en/x",
        "https://user@www.lotsawahouse.org/bo/x",
        "https://www.lotsawahouse.org:8080/bo/x",
    ],
)
def test_import_accepts_only_https_tibetan_lotsawa_url(url):
    with pytest.raises(KanavaError):
        lotsawa_url(url)


def test_redirect_destination_is_checked_before_fetch():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(KanavaError):
        fetch_lotsawa(URL, client)
    assert calls == [URL]


def test_ambiguous_body_fails_instead_of_guessing():
    with pytest.raises(KanavaError):
        extract_lotsawa((HTML + HTML).encode(), URL, URL)
