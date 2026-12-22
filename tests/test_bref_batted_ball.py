from pathlib import Path

from showdown.sources import bref

FIX = Path(__file__).parent / "fixtures" / "bref"


def _html(name):
    return (FIX / name).read_text()


def test_reads_player_ids_from_append_csv():
    rows = bref.tables(_html("2014-advanced-batting.html"))["players_advanced_batting"]
    ids = {r.get("_bref_id") for r in rows}
    assert "kinslia01" in ids and "ventuyo01" in ids and "jacksau01" in ids


def test_commented_league_table_is_parsed():
    parsed = bref.parse_season_batted_ball(_html("2014-advanced-batting-commented.html"), "batter")
    assert "kinslia01" in parsed
    mix = parsed["kinslia01"]
    assert abs(sum(mix[k] for k in ("GB", "LD", "FB", "PU")) - 1) < 1e-9
    assert abs(mix["LD"] - 0.223) < 1e-9
    assert abs(mix["GB"] - 0.385) < 1e-9
    assert abs(mix["FB"] - 0.285) < 1e-9
    # B-Ref FB% excludes pop-ups, so PU is the leftover BIP share.
    assert abs(mix["PU"] - 0.107) < 1e-9
    assert abs(mix["pull"] - 0.334) < 1e-9
    assert abs(mix["center"] - 0.507) < 1e-9
    assert abs(mix["oppo"] - 0.158) < 1e-9


def test_traded_player_uses_combined_row():
    parsed = bref.parse_season_batted_ball(_html("2014-advanced-batting.html"), "batter")
    mix = parsed["jacksau01"]
    # 2TM row, not the DET or SEA partials.
    assert abs(mix["LD"] - 0.296) < 1e-9
    assert abs(mix["GB"] - 0.421) < 1e-9
    assert abs(mix["FB"] - 0.242) < 1e-9
    tot_html = """
    <table id="players_advanced_batting"><tbody>
      <tr><td data-stat="name_display" data-append-csv="doejohn01">John Doe</td>
          <td data-stat="team_name_abbr">TOT</td><td data-stat="b_pa">600</td>
          <td data-stat="b_ld_perc">20.0</td><td data-stat="b_gb_perc">45.0</td>
          <td data-stat="b_fb_perc">25.0</td>
          <td data-stat="b_pull_perc">30.0</td><td data-stat="b_center_perc">50.0</td>
          <td data-stat="b_oppo_perc">20.0</td></tr>
      <tr><td data-stat="name_display" data-append-csv="doejohn01">John Doe</td>
          <td data-stat="team_name_abbr">NYA</td><td data-stat="b_pa">400</td>
          <td data-stat="b_ld_perc">10.0</td><td data-stat="b_gb_perc">70.0</td>
          <td data-stat="b_fb_perc">10.0</td>
          <td data-stat="b_pull_perc">10.0</td><td data-stat="b_center_perc">80.0</td>
          <td data-stat="b_oppo_perc">10.0</td></tr>
    </tbody></table>
    """
    tot = bref.parse_season_batted_ball(tot_html, "batter")["doejohn01"]
    assert abs(tot["LD"] - 0.20) < 1e-9 and abs(tot["GB"] - 0.45) < 1e-9


def test_pitcher_table_and_ventura_2014():
    parsed = bref.parse_season_batted_ball(_html("2014-advanced-pitching.html"), "pitcher")
    mix = parsed["ventuyo01"]
    assert abs(sum(mix[k] for k in ("GB", "LD", "FB", "PU")) - 1) < 1e-9
    assert abs(mix["LD"] - 0.237) < 1e-9
    assert abs(mix["GB"] - 0.468) < 1e-9
    assert abs(mix["FB"] - 0.209) < 1e-9
    assert abs(mix["PU"] - (1 - 0.237 - 0.468 - 0.209)) < 1e-9
    assert "pull" not in mix


def test_missing_batted_ball_columns_pre_coverage():
    parsed = bref.parse_season_batted_ball(_html("1987-advanced-batting.html"), "batter")
    assert parsed == {}
    league = bref.parse_league_batted_ball(_html("1987-advanced-batting.html"), "batter")
    assert league is None


def test_empty_player_rates_are_skipped():
    parsed = bref.parse_season_batted_ball(_html("2014-advanced-batting.html"), "batter")
    # Jerome Williams has a 2TM row with rates, but a HOU partial with blanks.
    # The combined row should still parse; a player with only blanks is omitted.
    html = """
    <table id="players_advanced_batting"><tbody>
      <tr><td data-stat="name_display" data-append-csv="blankpl01">Blank Player</td>
          <td data-stat="team_name_abbr">SEA</td><td data-stat="b_pa">0</td>
          <td data-stat="b_ld_perc"></td><td data-stat="b_gb_perc"></td>
          <td data-stat="b_fb_perc"></td></tr>
    </tbody></table>
    """
    assert "blankpl01" not in bref.parse_season_batted_ball(html, "batter")
    assert "willije01" in parsed


def test_league_average_row():
    mix = bref.parse_league_batted_ball(_html("2014-advanced-batting.html"), "batter")
    assert abs(mix["LD"] - 0.246) < 1e-9
    assert abs(mix["GB"] - 0.447) < 1e-9
    assert abs(mix["FB"] - 0.218) < 1e-9
    assert abs(mix["PU"] - 0.089) < 1e-9
    pit = bref.parse_league_batted_ball(_html("2014-advanced-pitching.html"), "batter")
    # Wrong kind looks at the batting team table, which isn't on the pitching page.
    assert pit is None
    pit = bref.parse_league_batted_ball(_html("2014-advanced-pitching.html"), "pitcher")
    assert abs(sum(pit.values()) - 1) < 1e-9


def test_popup_split_when_fb_includes_popups():
    # FanGraphs-style: LD+GB+FB = 100, no PU column. Split PU out of FB.
    mix = bref.mix_from_rates(0.24, 0.43, 0.33)
    assert abs(sum(mix.values()) - 1) < 1e-9
    pu = 0.33 * bref.PU_SHARE_OF_AIR
    assert abs(mix["PU"] - pu) < 1e-9
    assert abs(mix["FB"] - (0.33 - pu)) < 1e-9
    # Explicit PU column wins and the four rates are normalized.
    mix = bref.mix_from_rates(0.22, 0.40, 0.28, 0.10)
    assert abs(sum(mix.values()) - 1) < 1e-9
    assert abs(mix["PU"] - 0.10) < 1e-9


def test_explicit_pu_column_on_table():
    html = """
    <table id="players_advanced_pitching"><tbody>
      <tr><td data-stat="name_display" data-append-csv="ventuyo01">Yordano Ventura</td>
          <td data-stat="team_name_abbr">KCR</td><td data-stat="p_ip">183.0</td>
          <td data-stat="p_ld_perc">23.7</td><td data-stat="p_gb_perc">46.8</td>
          <td data-stat="p_fb_perc">20.9</td><td data-stat="p_pu_perc">8.6</td></tr>
    </tbody></table>
    """
    mix = bref.parse_season_batted_ball(html, "pitcher")["ventuyo01"]
    assert abs(mix["PU"] - 0.086) < 1e-9
    assert abs(sum(mix[k] for k in ("GB", "LD", "FB", "PU")) - 1) < 1e-9


def test_season_fetch_is_cached(monkeypatch):
    bref._SEASON_BB.clear()
    calls = []
    html = _html("2014-advanced-pitching.html")
    monkeypatch.setattr(bref, "get", lambda url: calls.append(url) or html)
    a = bref.season_batted_ball(2014, "pitcher")
    b = bref.season_batted_ball(2014, "pitcher")
    assert a is b and "ventuyo01" in a
    assert calls == ["https://www.baseball-reference.com/leagues/majors/2014-advanced-pitching.shtml"]
    bref._SEASON_BB.clear()
