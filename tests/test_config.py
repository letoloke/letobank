"""Tests for the small config file that remembers the last database."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from contapy.config import (
    ACCOUNT_COLUMN_KEYS,
    CHART_STYLES,
    DEFAULT_FRAME_COLORS,
    DEFAULT_FILE_CHOOSER,
    DEFAULT_LEDGER_STATUS,
    DEFAULT_LOAN_ALERT_DAYS,
    DEFAULT_SCHEDULED_COLUMNS,
    DEFAULT_STRIP_ORDER,
    FRAME_PANEL_KEYS,
    LEDGER_WINDOW_MODES,
    SCHEDULED_COLUMN_KEYS,
    STRIP_TABS,
    account_columns_choice,
    add_chooser_bookmark,
    apply_theme_snapshot,
    category_color_overrides,
    chart_style_choice,
    chooser_bookmarks,
    chooser_locations,
    chooser_sort,
    config_backup_dir,
    config_path,
    custom_themes,
    date_format_choice,
    delete_custom_theme,
    edit_sound_choice,
    edit_sound_enabled,
    edit_sound_file,
    edit_sound_volume,
    file_chooser_choice,
    last_chooser_location,
    remember_chooser_location,
    remember_chooser_sort,
    remove_chooser_bookmark,
    font_family_choice,
    font_weight_choice,
    font_weights_choice,
    frame_color_settings,
    last_database,
    ledger_status_choice,
    loan_alert_days,
    loan_overdue_alerts,
    ledger_window_mode,
    remember_account_columns,
    remember_category_colors,
    remember_chart_style,
    remember_custom_theme,
    remember_config_backup_dir,
    remember_database,
    remember_date_format,
    remember_edit_sound_choice,
    remember_edit_sound_enabled,
    remember_edit_sound_file,
    remember_edit_sound_volume,
    remember_file_chooser,
    remember_font_family,
    remember_font_weight,
    remember_font_weights,
    remember_frame_colors,
    remember_ledger_status,
    remember_loan_alert_days,
    remember_loan_overdue_alerts,
    remember_ledger_window_mode,
    remember_scheduled_columns,
    remember_strip_tab_order,
    remember_theme,
    resolved_frame_colors,
    scheduled_columns_choice,
    strip_tab_order,
    theme_choice,
    theme_snapshot,
)
from contapy.dates import DEFAULT_DATE_FORMAT
from contapy.omarchy import DEFAULT_THEME


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {"XDG_CONFIG_HOME": str(self.root / "config")}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_config_path_honours_xdg_config_home(self) -> None:
        self.assertEqual(
            config_path(self.env),
            self.root / "config" / "contapy" / "config.json",
        )

    def test_missing_config_returns_none(self) -> None:
        self.assertIsNone(last_database(self.env))

    def test_remember_and_read_back(self) -> None:
        database = self.root / "books" / "mi contapy.db"
        remember_database(database, self.env)
        self.assertEqual(last_database(self.env), database.resolve())
        self.assertEqual(
            config_path(self.env).read_text(encoding="utf-8"),
            '{\n  "database": "%s"\n}\n' % database.resolve(),
        )

    def test_remember_overwrites_previous_choice(self) -> None:
        first = self.root / "first.db"
        second = self.root / "second.db"
        remember_database(first, self.env)
        remember_database(second, self.env)
        self.assertEqual(last_database(self.env), second.resolve())

    def test_font_family_and_weight_round_trip(self) -> None:
        self.assertEqual(font_family_choice(self.env), "")
        self.assertEqual(font_weight_choice(self.env), 0)
        remember_font_family("JetBrains Mono", self.env)
        remember_font_weight(300, self.env)
        self.assertEqual(font_family_choice(self.env), "JetBrains Mono")
        self.assertEqual(font_weight_choice(self.env), 300)
        remember_font_family("", self.env)
        remember_font_weight(0, self.env)
        self.assertEqual(font_family_choice(self.env), "")
        self.assertEqual(font_weight_choice(self.env), 0)

    def test_font_weight_outside_range_falls_back_to_default(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"font_weight": 1200}', encoding="utf-8")
        self.assertEqual(font_weight_choice(self.env), 0)
        config.write_text('{"font_weight": "heavy"}', encoding="utf-8")
        self.assertEqual(font_weight_choice(self.env), 0)

    def test_font_weights_are_stored_per_role(self) -> None:
        remember_font_weights(
            {"body": 300, "heading": 500, "emphasis": 700}, self.env
        )
        self.assertEqual(
            font_weights_choice(self.env),
            {"body": 300, "heading": 500, "emphasis": 700},
        )
        self.assertEqual(font_weight_choice(self.env, "heading"), 500)
        remember_font_weight(400, self.env, role="heading")
        self.assertEqual(font_weight_choice(self.env, "heading"), 400)
        self.assertEqual(font_weight_choice(self.env, "body"), 300)

    def test_legacy_single_weight_applies_to_every_role(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"font_weight": 300}', encoding="utf-8")
        self.assertEqual(
            font_weights_choice(self.env),
            {"body": 300, "heading": 300, "emphasis": 300},
        )

    def test_frame_colors_default_to_theme_colors(self) -> None:
        self.assertEqual(resolved_frame_colors(self.env), DEFAULT_FRAME_COLORS)
        self.assertEqual(DEFAULT_FRAME_COLORS["spending"], "#d2666e")
        self.assertEqual(DEFAULT_FRAME_COLORS["revenue"], "#d2666e")

    def test_single_frame_color_applies_to_every_panel(self) -> None:
        remember_frame_colors(
            {"mode": "single", "single": "#123456", "panels": {}}, self.env
        )
        expected = {key: "#123456" for key in FRAME_PANEL_KEYS}
        self.assertEqual(resolved_frame_colors(self.env), expected)

    def test_custom_frame_colors_merge_with_defaults(self) -> None:
        remember_frame_colors(
            {
                "mode": "custom",
                "single": "",
                "panels": {"accounts": "#ABCDEF"},
            },
            self.env,
        )
        colors = resolved_frame_colors(self.env)
        self.assertEqual(colors["accounts"], "#abcdef")
        self.assertEqual(colors["budgets"], DEFAULT_FRAME_COLORS["budgets"])

    def test_invalid_frame_colors_are_ignored(self) -> None:
        remember_frame_colors(
            {
                "mode": "custom",
                "single": "red",
                "panels": {"accounts": "nope"},
            },
            self.env,
        )
        self.assertEqual(frame_color_settings(self.env)["mode"], "custom")
        self.assertEqual(
            resolved_frame_colors(self.env)["accounts"],
            DEFAULT_FRAME_COLORS["accounts"],
        )

    def test_chart_style_defaults_and_round_trips(self) -> None:
        self.assertEqual(chart_style_choice(self.env), "donut")
        for style in CHART_STYLES:
            remember_chart_style(style, self.env)
            self.assertEqual(chart_style_choice(self.env), style)
        remember_chart_style("treemap", self.env)
        self.assertEqual(chart_style_choice(self.env), "donut")

    def test_category_color_overrides_round_trip(self) -> None:
        self.assertEqual(category_color_overrides(self.env), {})
        remember_category_colors(
            {"renta": "#ABCDEF", "bad": "not-a-color"}, self.env
        )
        self.assertEqual(
            category_color_overrides(self.env), {"renta": "#abcdef"}
        )
        remember_category_colors({}, self.env)
        self.assertEqual(category_color_overrides(self.env), {})

    def test_strip_tab_order_defaults_to_remind_first(self) -> None:
        self.assertEqual(strip_tab_order(self.env), list(DEFAULT_STRIP_ORDER))
        remember_strip_tab_order(
            ["Future", "Remind", "Scheduled"], self.env
        )
        self.assertEqual(
            strip_tab_order(self.env), ["Future", "Remind", "Scheduled"]
        )
        remember_strip_tab_order(["Remind", "Remind", "Bogus"], self.env)
        order = strip_tab_order(self.env)
        self.assertEqual(order[0], "Remind")
        self.assertEqual(set(order), set(STRIP_TABS))

    def test_account_columns_default_to_all_and_keep_reconciled(self) -> None:
        self.assertEqual(
            account_columns_choice(self.env), list(ACCOUNT_COLUMN_KEYS)
        )
        remember_account_columns(["today"], self.env)
        self.assertEqual(
            account_columns_choice(self.env), ["reconciled", "today"]
        )
        remember_account_columns(["reconciled", "cleared"], self.env)
        self.assertEqual(
            account_columns_choice(self.env), ["reconciled", "cleared"]
        )
        remember_account_columns([], self.env)
        self.assertEqual(account_columns_choice(self.env), ["reconciled"])

    def test_scheduled_columns_default_to_all_and_round_trip(self) -> None:
        self.assertEqual(
            scheduled_columns_choice(self.env),
            list(DEFAULT_SCHEDULED_COLUMNS),
        )
        remember_scheduled_columns(["date", "payee", "memo"], self.env)
        self.assertEqual(
            scheduled_columns_choice(self.env), ["date", "payee", "memo"]
        )
        remember_scheduled_columns(["memo", "bogus", "memo"], self.env)
        self.assertEqual(scheduled_columns_choice(self.env), ["memo"])
        remember_scheduled_columns([], self.env)
        self.assertEqual(
            scheduled_columns_choice(self.env),
            list(DEFAULT_SCHEDULED_COLUMNS),
        )

    def test_custom_theme_round_trip_and_apply(self) -> None:
        snapshot = {
            "base": "letobank-cli",
            "font_family": "JetBrains Mono",
            "font_weights": {"body": 300, "heading": 500, "emphasis": 700},
            "frame_colors": {
                "mode": "single",
                "single": "#123456",
                "panels": {},
            },
            "category_colors": {"renta": "#abcdef"},
            "chart_style": "pie",
        }
        remember_custom_theme("Mine", snapshot, self.env)
        self.assertEqual(custom_themes(self.env), {"Mine": snapshot})

        apply_theme_snapshot(snapshot, self.env)
        self.assertEqual(theme_choice(self.env), "letobank-cli")
        self.assertEqual(font_family_choice(self.env), "JetBrains Mono")
        self.assertEqual(font_weights_choice(self.env)["body"], 300)
        self.assertEqual(frame_color_settings(self.env)["mode"], "single")
        self.assertEqual(
            category_color_overrides(self.env), {"renta": "#abcdef"}
        )
        self.assertEqual(chart_style_choice(self.env), "pie")

        delete_custom_theme("Mine", self.env)
        self.assertEqual(custom_themes(self.env), {})

    def test_theme_snapshot_matches_saved_settings(self) -> None:
        remember_theme("one-dark", self.env)
        remember_font_family("Noto Sans Mono", self.env)
        remember_font_weights({"body": 400}, self.env)
        remember_chart_style("bars", self.env)
        snapshot = theme_snapshot(self.env)
        self.assertEqual(snapshot["base"], "one-dark")
        self.assertEqual(snapshot["font_family"], "Noto Sans Mono")
        self.assertEqual(snapshot["font_weights"], {"body": 400})
        self.assertEqual(snapshot["chart_style"], "bars")

    def test_ledger_window_mode_defaults_to_tile(self) -> None:
        self.assertEqual(ledger_window_mode(self.env), "tile")
        self.assertEqual(set(LEDGER_WINDOW_MODES), {"tile", "float"})
        remember_ledger_window_mode("float", self.env)
        self.assertEqual(ledger_window_mode(self.env), "float")
        remember_ledger_window_mode("bogus", self.env)
        self.assertEqual(ledger_window_mode(self.env), "tile")

    def test_corrupt_config_returns_none(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text("not json", encoding="utf-8")
        self.assertIsNone(last_database(self.env))

    def test_non_database_json_returns_none(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"database": 42}', encoding="utf-8")
        self.assertIsNone(last_database(self.env))

    def test_blank_database_returns_none(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"database": "   "}', encoding="utf-8")
        self.assertIsNone(last_database(self.env))

    def test_theme_defaults_to_the_branch_default(self) -> None:
        self.assertEqual(theme_choice(self.env), DEFAULT_THEME)

    def test_remember_theme_round_trip(self) -> None:
        remember_theme("tokyo-night", self.env)
        self.assertEqual(theme_choice(self.env), "tokyo-night")

    def test_blank_saved_theme_falls_back_to_the_default(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"theme": "  "}', encoding="utf-8")
        self.assertEqual(theme_choice(self.env), DEFAULT_THEME)

    def test_date_format_defaults_to_year_slash_month_slash_day(self) -> None:
        self.assertEqual(date_format_choice(self.env), DEFAULT_DATE_FORMAT)
        self.assertEqual(date_format_choice(self.env), "yyyy/mmm/dd")

    def test_edit_sound_defaults_and_round_trips(self) -> None:
        self.assertTrue(edit_sound_enabled(self.env))
        self.assertEqual(edit_sound_choice(self.env), "chime")
        self.assertEqual(edit_sound_volume(self.env), 70)
        self.assertEqual(edit_sound_file(self.env), "")

        remember_edit_sound_enabled(False, self.env)
        remember_edit_sound_choice("bell", self.env)
        remember_edit_sound_volume(35, self.env)
        remember_edit_sound_file("/tmp/my-sound.wav", self.env)
        self.assertFalse(edit_sound_enabled(self.env))
        self.assertEqual(edit_sound_choice(self.env), "bell")
        self.assertEqual(edit_sound_volume(self.env), 35)
        self.assertEqual(edit_sound_file(self.env), "/tmp/my-sound.wav")

        remember_edit_sound_choice("unknown", self.env)
        remember_edit_sound_volume(500, self.env)
        remember_edit_sound_file("", self.env)
        self.assertEqual(edit_sound_choice(self.env), "chime")
        self.assertEqual(edit_sound_volume(self.env), 100)
        self.assertEqual(edit_sound_file(self.env), "")

    def test_remember_date_format_round_trip(self) -> None:
        remember_date_format("dd/mm/yyyy", self.env)
        self.assertEqual(date_format_choice(self.env), "dd/mm/yyyy")

    def test_file_chooser_defaults_to_letobank_and_round_trips(self) -> None:
        self.assertEqual(file_chooser_choice(self.env), DEFAULT_FILE_CHOOSER)
        self.assertEqual(file_chooser_choice(self.env), "letobank")
        remember_file_chooser("portal", self.env)
        self.assertEqual(file_chooser_choice(self.env), "portal")
        remember_file_chooser("bogus", self.env)
        self.assertEqual(file_chooser_choice(self.env), DEFAULT_FILE_CHOOSER)

    def test_chooser_locations_are_remembered_per_key(self) -> None:
        mercado = self.root / "imports" / "mercado"
        mercado.mkdir(parents=True)
        airbnb = self.root / "imports" / "airbnb"
        airbnb.mkdir(parents=True)

        self.assertIsNone(
            last_chooser_location("import.mercadopago", self.env)
        )
        remember_chooser_location("import.mercadopago", mercado, self.env)
        remember_chooser_location(
            "import.airbnb", airbnb / "export.csv", self.env
        )

        self.assertEqual(
            last_chooser_location("import.mercadopago", self.env),
            mercado,
        )
        self.assertEqual(
            last_chooser_location("import.airbnb", self.env), airbnb
        )
        self.assertIsNone(
            last_chooser_location("import.banamex", self.env)
        )
        self.assertEqual(
            chooser_locations(self.env)["import.mercadopago"],
            str(mercado),
        )

    def test_chooser_locations_prune_missing_folders(self) -> None:
        gone = self.root / "gone"
        gone.mkdir()
        keep = self.root / "keep"
        keep.mkdir()
        remember_chooser_location("gone", gone, self.env)
        gone.rmdir()
        remember_chooser_location("keep", keep, self.env)

        self.assertIsNone(last_chooser_location("gone", self.env))
        self.assertEqual(last_chooser_location("keep", self.env), keep)

    def test_chooser_location_ignores_an_empty_key(self) -> None:
        keep = self.root / "keep"
        keep.mkdir()
        remember_chooser_location("", keep, self.env)
        self.assertEqual(chooser_locations(self.env), {})

    def test_chooser_bookmarks_round_trip_and_prune(self) -> None:
        first = self.root / "bookmarks" / "first"
        second = self.root / "bookmarks" / "second"
        first.mkdir(parents=True)
        second.mkdir(parents=True)

        self.assertEqual(chooser_bookmarks(self.env), [])
        self.assertTrue(add_chooser_bookmark(first, self.env))
        self.assertTrue(add_chooser_bookmark(second, self.env))
        self.assertFalse(add_chooser_bookmark(first, self.env))
        self.assertEqual(
            chooser_bookmarks(self.env),
            [first.resolve(), second.resolve()],
        )

        self.assertTrue(remove_chooser_bookmark(first, self.env))
        self.assertFalse(remove_chooser_bookmark(first, self.env))
        self.assertEqual(chooser_bookmarks(self.env), [second.resolve()])

        second.rmdir()
        self.assertEqual(chooser_bookmarks(self.env), [])

    def test_chooser_bookmark_rejects_a_file(self) -> None:
        path = self.root / "not-a-folder.txt"
        path.write_text("x", encoding="utf-8")
        self.assertFalse(add_chooser_bookmark(path, self.env))

    def test_config_backup_dir_round_trip_and_clear(self) -> None:
        folder = self.root / "backups"
        folder.mkdir()
        self.assertIsNone(config_backup_dir(self.env))
        remember_config_backup_dir(folder, self.env)
        self.assertEqual(config_backup_dir(self.env), folder)
        remember_config_backup_dir(None, self.env)
        self.assertIsNone(config_backup_dir(self.env))

    def test_chooser_sorts_are_remembered_per_key(self) -> None:
        self.assertIsNone(chooser_sort("import.mercadopago", self.env))
        remember_chooser_sort(
            "import.mercadopago", "created", True, self.env
        )
        remember_chooser_sort("import.airbnb", "size", False, self.env)

        self.assertEqual(
            chooser_sort("import.mercadopago", self.env),
            ("created", True),
        )
        self.assertEqual(
            chooser_sort("import.airbnb", self.env), ("size", False)
        )
        self.assertIsNone(chooser_sort("import.banamex", self.env))

    def test_chooser_sort_ignores_invalid_values(self) -> None:
        remember_chooser_sort("import.csv", "sideways", True, self.env)
        self.assertIsNone(chooser_sort("import.csv", self.env))
        remember_chooser_sort("", "name", False, self.env)
        self.assertIsNone(chooser_sort("", self.env))

    def test_invalid_saved_date_format_falls_back_to_default(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"date_format": "sideways"}', encoding="utf-8")
        self.assertEqual(date_format_choice(self.env), DEFAULT_DATE_FORMAT)

    def test_ledger_status_defaults_to_any(self) -> None:
        self.assertEqual(ledger_status_choice(self.env), DEFAULT_LEDGER_STATUS)
        self.assertEqual(ledger_status_choice(self.env), "any")

    def test_remember_ledger_status_round_trip(self) -> None:
        remember_ledger_status("unreconciled", self.env)
        self.assertEqual(ledger_status_choice(self.env), "unreconciled")

    def test_invalid_saved_ledger_status_falls_back_to_any(self) -> None:
        config = config_path(self.env)
        config.parent.mkdir(parents=True)
        config.write_text('{"ledger_status": "exploded"}', encoding="utf-8")
        self.assertEqual(ledger_status_choice(self.env), "any")

    def test_loan_alert_days_default_and_round_trip(self) -> None:
        self.assertEqual(
            loan_alert_days(self.env), list(DEFAULT_LOAN_ALERT_DAYS)
        )
        remember_loan_alert_days([10, 2, 0], self.env)
        self.assertEqual(loan_alert_days(self.env), [10, 2, 0])

    def test_loan_overdue_alerts_default_and_round_trip(self) -> None:
        self.assertTrue(loan_overdue_alerts(self.env))
        remember_loan_overdue_alerts(False, self.env)
        self.assertFalse(loan_overdue_alerts(self.env))


if __name__ == "__main__":
    unittest.main()
