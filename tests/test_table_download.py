import csv
import io
from unittest.mock import patch

from frontend.views import table


def test_explicit_csv_download_preserves_values_and_does_not_rerun():
    rows = [{'Campaign': 'Citizen, 日本', 'Spend': 'CAD 12.00', 'Conversions': 0, 'Unavailable': None}]
    with patch('frontend.views.st') as ui:
        table(rows, download_name='google-campaign-performance_2026-11-01_2026-11-14.csv')
    args = ui.download_button.call_args.kwargs
    assert args['on_click'] == 'ignore'
    assert args['mime'] == 'text/csv'
    assert args['data'].startswith(b'\xef\xbb\xbf')
    decoded = list(csv.DictReader(io.StringIO(args['data'].decode('utf-8-sig'))))
    assert decoded == [{'Campaign': 'Citizen, 日本', 'Spend': 'CAD 12.00', 'Conversions': '0', 'Unavailable': ''}]


def test_no_download_for_empty_table():
    with patch('frontend.views.st') as ui:
        table([], download_name='empty.csv')
    ui.download_button.assert_not_called()


def test_tables_without_named_export_have_distinct_csv_downloads():
    with patch('frontend.views.st') as ui:
        table([{'Platform': 'Facebook', 'Spend': 12}])
        table([{'Platform': 'Instagram', 'Spend': 8}])
    first, second = [call.kwargs for call in ui.download_button.call_args_list]
    assert first['file_name'].endswith('.csv')
    assert first['key'] != second['key']
    assert first['on_click'] == second['on_click'] == 'ignore'
    assert 'Facebook' in first['data'].decode('utf-8-sig')


def test_identical_downloads_in_tabs_and_loops_retain_distinct_stable_keys():
    from frontend.views import begin_table_render

    def render(amount):
        begin_table_render()
        with patch("frontend.views.st") as ui:
            for name, section in [(None, None), ("same.csv", None), (None, "campaign:one")]:
                for _ in range(2):
                    table([{"Spend": amount}], download_name=name, widget_key=section)
        exports = [call.kwargs for call in ui.download_button.call_args_list]
        frames = [call.kwargs["key"] for call in ui.dataframe.call_args_list]
        assert exports[0]["file_name"] == exports[1]["file_name"]
        assert exports[2]["file_name"] == exports[3]["file_name"] == "same.csv"
        assert len({x["data"] for x in exports}) == 1
        keys = frames + [x["key"] for x in exports]
        assert len(keys) == len(set(keys)) == 12
        return keys

    assert render(0) == render(42)


def test_streamlit_identical_table_downloads_across_tabs():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string("""
import streamlit as st
from frontend.views import begin_table_render, table
begin_table_render()
for tab in st.tabs(["Campaigns", "Ads"]):
    with tab:
        for i in range(2):
            table([{"Result": 0}])
            table([{"Result": 0}], download_name="same.csv")
""").run()
    assert not app.exception
    assert len(app.get("download_button")) == 8
    app.run()
    assert not app.exception
    assert len(app.get("download_button")) == 8
