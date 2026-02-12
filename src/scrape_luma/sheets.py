import gspread
from google.oauth2.service_account import Credentials

from scrape_luma.config import DEFAULT_CREDENTIALS_PATH
from scrape_luma.models import GuestRow

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _get_client(credentials_path: str | None = None) -> gspread.Client:
    path = credentials_path or str(DEFAULT_CREDENTIALS_PATH)
    creds = Credentials.from_service_account_file(path, scopes=SCOPES)
    return gspread.authorize(creds)


def create_or_open(
    title: str,
    share_with: str | None = None,
    credentials_path: str | None = None,
) -> gspread.Spreadsheet:
    client = _get_client(credentials_path)

    # Try to open existing spreadsheet by title
    try:
        spreadsheet = client.open(title)
    except gspread.SpreadsheetNotFound:
        spreadsheet = client.create(title)

    if share_with:
        spreadsheet.share(share_with, perm_type="user", role="writer")

    return spreadsheet


def write_guests(spreadsheet: gspread.Spreadsheet, guests: list[GuestRow]) -> None:
    worksheet = spreadsheet.sheet1
    worksheet.clear()

    rows = [GuestRow.header()] + [g.to_row() for g in guests]
    worksheet.update(rows, value_input_option="USER_ENTERED")

    # Auto-resize: bold the header
    worksheet.format("1:1", {"textFormat": {"bold": True}})


def test_connection(
    share_with: str | None = None,
    credentials_path: str | None = None,
) -> str:
    """Create a test spreadsheet and return its URL."""
    spreadsheet = create_or_open(
        "scrape-luma test", share_with=share_with, credentials_path=credentials_path
    )
    ws = spreadsheet.sheet1
    ws.update([[f"Connection test successful"]], value_input_option="USER_ENTERED")
    return spreadsheet.url
