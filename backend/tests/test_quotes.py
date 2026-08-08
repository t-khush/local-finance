from backend.app.services.quotes import is_cusip, to_yahoo_symbol


def test_maps_brokerage_class_symbols_for_yahoo():
    assert to_yahoo_symbol("BRKB") == "BRK-B"
    assert to_yahoo_symbol("BRK.B") == "BRK-B"
    assert to_yahoo_symbol("VTI") == "VTI"


def test_detects_cusips_without_treating_normal_tickers_as_cusips():
    assert is_cusip("59101F100") is True
    assert is_cusip("856918651") is True
    assert is_cusip("BRKB") is False
