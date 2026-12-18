"""Small test-only CSV reader; not a production import path."""
import io
import pandas as pd


def parse_csv(content, kind):
    frame = pd.read_csv(io.BytesIO(content))
    if kind == "equity_monthly":
        for name in ("eligible_at_start", "is_terminal"):
            frame[name] = frame[name].astype(bool)
    return frame, {}
