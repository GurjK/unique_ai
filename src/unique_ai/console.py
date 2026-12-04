"""Console formatting shared by pipeline reports."""

import sys

import polars as pl


def print_section(title: str) -> None:
    print(f"\n\n{'=' * 80}\n{title}\n{'=' * 80}\n")


def print_table(frame: pl.DataFrame) -> None:
    """Print a bordered table that also works in non-UTF-8 terminals."""
    encoding = sys.stdout.encoding or "utf-8"
    if encoding.lower().replace("-", "") != "utf8":
        frame = frame.with_columns(
            pl.col(pl.String).map_elements(
                lambda value: value.encode(encoding, errors="backslashreplace").decode(encoding),
                return_dtype=pl.String,
            )
        )
    with pl.Config(
        tbl_formatting="ASCII_FULL",
        tbl_cols=-1,
        tbl_rows=-1,
        tbl_hide_dataframe_shape=True,
        tbl_hide_column_data_types=True,
        tbl_width_chars=240,
        fmt_str_lengths=500,
    ):
        table = str(frame)
    print(table.encode(encoding, errors="backslashreplace").decode(encoding))
