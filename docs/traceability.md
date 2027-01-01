<!-- docs/traceability.md: where each requirement of SRS.md is implemented and what checks it (Phase 10). -->
# Traceability

All 112 requirements of [SRS.md](../SRS.md), checked on 1 January 2027. Every functional requirement and constraint is implemented. Of the quality requirements, NFR-PER-03 has an amended target and NFR-POR-01 has not been checked on macOS.

**Browser check** means that no automated test covers it. It was checked with a script that drove headless Chrome, or ran the same JavaScript in Node with a fake feed. That script is not part of this project, so check these by hand after a change; the steps in SRS 13.3 cover the main ones.

27 functional requirements have only a browser check: FR-RAD-01, FR-RAD-02, FR-RAD-03, FR-RAD-04, FR-RAD-05, FR-RAD-06, FR-RAD-07, FR-RAD-08, FR-RAD-10, FR-RAD-11, FR-RAD-12, FR-RAD-13, FR-RAD-14, FR-CON-06, FR-CON-11, FR-CON-12, FR-CON-13, FR-LIV-04, FR-LIV-05, FR-LIV-06, FR-LIV-07, FR-ANA-10, FR-AI-01, FR-AI-02, FR-AI-14, FR-AI-15, FR-PUB-11.

## Constraints (SRS 2.4)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| C-01 | Constraint | Yes | [ai/gemini.py](../ai/gemini.py): `ApiError`, `Gemini.ask`; [ai/parser.py](../ai/parser.py): `parse_command` | test_gemini: `test_rate_limit_falls_back_at_once`, `test_no_key` |
| C-02 | Constraint | Yes | every .py file imports the standard library only | Import scan |
| C-03 | Constraint | Yes | [web/index.html](../web/index.html): plain script tags; [web/analytics.html](../web/analytics.html): plain script tags | Inspection |
| C-04 | Constraint | Yes | [ai/gemini.py](../ai/gemini.py): `exchange`; [server.py](../server.py): `post_command` | test_gemini: `test_reply_that_quotes_the_key_is_not_logged`; test_api: `test_secrets_stay_out_of_logs_and_answers` |
| C-05 | Constraint | Yes | [web/js/sim.js](../web/js/sim.js): `instruct`; [ai/parser.py](../ai/parser.py): `refuse_live` | test_api: `test_live_mode_is_refused_and_not_logged`; Browser check |

## Radar and simulation (SRS 4)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-RAD-01 | Must | Yes | [web/js/radar.js](../web/js/radar.js): `drawScope`, `drawRunway` | Browser check |
| FR-RAD-02 | Must | Yes | [web/js/app.js](../web/js/app.js): `setUpControls`, `setAirport` | Browser check |
| FR-RAD-03 | Could | Yes | [web/js/radar.js](../web/js/radar.js): `drawSweep` | Browser check |
| FR-RAD-04 | Must | Yes | [web/js/radar.js](../web/js/radar.js): `drawAircraft`, `drawLabels`, `levelLine` | Browser check |
| FR-RAD-05 | Must | Yes | [web/js/radar.js](../web/js/radar.js): `colourOf`, `drawAircraft` | Browser check |
| FR-RAD-06 | Must | Yes | [web/js/radar.js](../web/js/radar.js): `pick`, `drawPath`; [web/js/app.js](../web/js/app.js): `select`, `selectNext` | Browser check |
| FR-RAD-07 | Must | Yes | [web/js/app.js](../web/js/app.js): `updatePanel`, `submitInstruction`; [web/js/sim.js](../web/js/sim.js): `instruct` | Browser check |
| FR-RAD-08 | Must | Yes | [web/js/sim.js](../web/js/sim.js): `spawn`, `flyInWorld`, `trim`, `step` | Browser check |
| FR-RAD-09 | Must | Yes | [web/js/sim.js](../web/js/sim.js): `turn`, `climb`, `flyStep`, `inSteps` | conflict.test.js: “FR-CON-01: prediction matches the simulator…”, “FR-AI-13: a forced turn direction…” |
| FR-RAD-10 | Must | Yes | [web/js/app.js](../web/js/app.js): `setUpControls`, `setMode`, `setPaused`; [web/js/sim.js](../web/js/sim.js): `seed`, `injectConflict` | Browser check |
| FR-RAD-11 | Should | Yes | [web/js/app.js](../web/js/app.js): `logEvent`, `logConflictChanges` | Browser check |
| FR-RAD-12 | Must | Yes | [web/js/app.js](../web/js/app.js): `updatePanel`; [web/index.html](../web/index.html): legend | Browser check |
| FR-RAD-13 | Could | Yes | [web/js/app.js](../web/js/app.js): `loadSettings`, `saveSettings` | Browser check |
| FR-RAD-14 | Should | Yes | [web/style.css](../web/style.css): `max-width: 899.98px` | Browser check |

## Conflict detection and resolution (SRS 5)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-CON-01 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `predict`, `makeTrack` | conflict.test.js: “FR-CON-01: prediction matches the simulator…”, “FR-CON-01: with no clearance…” |
| FR-CON-02 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `predictAll` | conflict.test.js: “FR-CON-02: ground and low traffic…” |
| FR-CON-03 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `cannotMeet`, `cpa` | conflict.test.js: “FR-CON-03: a cleared speed increase…”, “FR-CON-03: stage A never hides…” |
| FR-CON-04 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `checkPair` | conflict.test.js: “FR-CON-04: head-on conflict…”, “FR-CON-04: vertical separation…” |
| FR-CON-05 | Must | Yes | [web/js/app.js](../web/js/app.js): `frame`, `runConflictEngine`; [web/js/conflict.js](../web/js/conflict.js): `detectTracks` | conflict.test.js: FR-CON-05: losses come first (order); Browser check (timing) |
| FR-CON-06 | Must | Yes | [web/js/app.js](../web/js/app.js): `changeSeparation`, `setMode` | Browser check |
| FR-CON-07 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `resolve`, `singleOptions`, `staysApart` | conflict.test.js: “FR-CON-07, 10: cheapest first…”, “FR-CON-07: a fix that would hit…”, “FR-CON-07: levels stay…”, 200 random scenarios |
| FR-CON-08 | Should | Yes | [web/js/conflict.js](../web/js/conflict.js): `combinedOptions` | conflict.test.js: “FR-CON-08: both aircraft move…” |
| FR-CON-09 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `resolve`, `staysApart` | conflict.test.js: “FR-CON-09: after a loss…” |
| FR-CON-10 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `levelChange`, `turnBy` | conflict.test.js: “FR-CON-07, 10: cheapest first…” |
| FR-CON-11 | Must | Yes | [web/js/app.js](../web/js/app.js): `createCard`, `createFixRow`, `renderConflicts` | Browser check |
| FR-CON-12 | Should | Yes | [web/js/app.js](../web/js/app.js): `autoResolve` | Browser check |
| FR-CON-13 | Must | Yes | [web/js/radar.js](../web/js/radar.js): `drawConflict` | Browser check |

## Live data (SRS 6)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-LIV-01 | Must | Yes | [web/js/live.js](../web/js/live.js): `SOURCES`; [server.py](../server.py): `get_adsblol`, `get_opensky` | test_api: `test_adsblol_passes_the_feed_json_on`, `test_opensky_passes_the_box_on`; Browser check |
| FR-LIV-02 | Must | Yes | [web/js/live.js](../web/js/live.js): `hasProxy`, `request` | test_api: `test_health`; Browser check |
| FR-LIV-03 | Must | Yes | [web/js/live.js](../web/js/live.js): `poll` | live.test.js: “live polls go on behind the recording…”; Browser check |
| FR-LIV-04 | Must | Yes | [web/js/live.js](../web/js/live.js): `parseAdsbLol`, `parseOpenSky` | Browser check |
| FR-LIV-05 | Should | Yes | [web/js/live.js](../web/js/live.js): `merge`, `glide` | Browser check |
| FR-LIV-06 | Must | Yes | [web/js/live.js](../web/js/live.js): `merge`, `moveTo` | Browser check |
| FR-LIV-07 | Should | Yes | [web/js/live.js](../web/js/live.js): `aircraft` | Browser check |
| FR-LIV-08 | Must | Yes | [web/js/live.js](../web/js/live.js): `status`, `request` | live.test.js: “the status line and the credit…”; test_api: `test_rate_limit_is_passed_on_and_not_cached`; Browser check |
| FR-LIV-09 | Must | Yes | [web/js/app.js](../web/js/app.js): `createFixRow`, `updatePanel`, `submitInstruction`; [web/js/command.js](../web/js/command.js): `refuse`; [ai/parser.py](../ai/parser.py): `refuse_live` | test_api: `test_live_mode_is_refused_and_not_logged`; Browser check |
| FR-LIV-10 | Could | Yes | [server.py](../server.py): `OpenSkyLogin`, `fetch_opensky` | test_api: `test_token_is_reused_until_it_nearly_expires`, `test_failed_login_falls_back_to_anonymous`, `test_refused_token_falls_back_to_anonymous` |
| FR-LIV-11 | Must | Yes | [pipeline/feeds.py](../pipeline/feeds.py): `LiveSources`; [server.py](../server.py): `send_feed`; [web/js/live.js](../web/js/live.js): `credits`; [web/js/app.js](../web/js/app.js): `showCredits` | test_api: `test_adsbfi_answers_when_adsblol_fails`, `test_a_failed_source_rests_and_is_then_tried_again`, `test_adsbfi_is_asked_at_most_once_per_second`; live.test.js: “the status line and the credit…”; Browser check |
| FR-LIV-12 | Must | Yes | [web/js/replay.js](../web/js/replay.js): `createReplay`; [web/js/live.js](../web/js/live.js): `startReplay`, `banner`; [web/js/app.js](../web/js/app.js): `feedSwitched`, `shownAirport`; [pipeline/record_sample.py](../pipeline/record_sample.py): `build` | live.test.js: 15 tests; test_pipeline: `test_reports_become_differences`; Browser check |

## Data pipeline (SRS 7)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-PIP-01 | Must | Yes | [pipeline/collector.py](../pipeline/collector.py): `Collector`, `main`; [pipeline/feeds.py](../pipeline/feeds.py): `fetch_adsblol`; [server.py](../server.py): `main` | test_pipeline: `test_records_each_airport`, `test_background_thread_stops`, `test_command_line_values` |
| FR-PIP-02 | Must | Yes | [pipeline/feeds.py](../pipeline/feeds.py): `clean`, `is_valid` | test_pipeline: `test_rule_1_no_position`, `test_rule_2_stale`, `test_rule_3_invalid`, `test_rule_4_duplicate_keeps_the_freshest`, `test_rule_5_range` |
| FR-PIP-03 | Must | Yes | [pipeline/feeds.py](../pipeline/feeds.py): `normalise` | test_pipeline: `test_normalised_row`, `test_airline_needs_three_letters_then_a_digit` |
| FR-PIP-04 | Must | Yes | [pipeline/db.py](../pipeline/db.py): `save_snapshot` | test_pipeline: `test_snapshot_and_positions`, `test_a_failed_snapshot_stores_nothing` |
| FR-PIP-05 | Must | Yes | [pipeline/detect.py](../pipeline/detect.py): `find_conflicts`, `check_pair` | test_pipeline: `test_head_on_is_predicted`, `test_loss_of_separation`, `test_vertical_separation_is_respected` |
| FR-PIP-06 | Must | Yes | [pipeline/detect.py](../pipeline/detect.py): `EncounterTracker`; [pipeline/db.py](../pipeline/db.py): `save_encounters`, `close_open_encounters` | test_pipeline: `test_several_snapshots_make_one_encounter`, `test_prediction_never_replaces_a_loss`, `test_restart_closes_open_encounters` |
| FR-PIP-07 | Must | Yes | [pipeline/collector.py](../pipeline/collector.py): `Collector` | test_pipeline: `test_keeps_running_through_errors`, `test_error_is_in_the_status` |
| FR-PIP-08 | Should | Yes | [pipeline/collector.py](../pipeline/collector.py): `Collector`; [server.py](../server.py): `do_GET` | test_api: `test_collector_status` |
| FR-PIP-09 | Must | Yes | [pipeline/seed_demo.py](../pipeline/seed_demo.py): `Traffic`, `Flight`, `seed` | test_pipeline: `test_everything_is_marked_synthetic`, `test_same_seed_gives_the_same_data_and_replaces_it`, `test_routes`, `test_daily_curve` |
| FR-PIP-10 | Must | Yes | [pipeline/db.py](../pipeline/db.py): `connect` | test_pipeline: `test_schema_matches_the_srs`, `test_reading_while_writing` |

## Analytics (SRS 8)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-ANA-01 | Must | Yes | [analysis/queries.sql](../analysis/queries.sql): all queries; [pipeline/analytics.py](../pipeline/analytics.py): `load_queries`, `run_query` | test_pipeline: `test_every_sql_query_runs`, `test_queries_run_without_data` |
| FR-ANA-02 | Must | Yes | [analysis/queries.sql](../analysis/queries.sql): all queries | test_pipeline: `test_encounter_totals_agree_in_every_table`, `test_traffic_totals_agree_in_every_table`, `test_flights_and_airlines`, `test_peak_and_busiest_hours` |
| FR-ANA-03 | Must | Yes | [analysis/queries.sql](../analysis/queries.sql): `hourly`; [pipeline/analytics.py](../pipeline/analytics.py): `build_report` | test_pipeline: `test_local_time`, `test_period_counts_back_from_the_latest_data` |
| FR-ANA-04 | Must | Yes | [analysis/queries.sql](../analysis/queries.sql): `hotspots`; [pipeline/analytics.py](../pipeline/analytics.py): `from_airport` | test_pipeline: `test_every_encounter_is_in_exactly_one_cell`, `test_distance_and_bearing` |
| FR-ANA-05 | Must | Yes | [pipeline/analytics.py](../pipeline/analytics.py): `find`, `headline`, `sentences` | test_pipeline: `test_findings_agree_with_tables` |
| FR-ANA-06 | Must | Yes | [web/js/analytics.js](../web/js/analytics.js): `renderLead`, `renderMap`, `renderHourly`, `renderHeatmap`, `renderBands`, `renderTables`, `showCollector` | test_api: `test_analytics_report` (data only); Browser check |
| FR-ANA-07 | Should | Yes | [pipeline/analytics.py](../pipeline/analytics.py): `to_csv`, `main`; [server.py](../server.py): `get_export` | test_pipeline: `test_csv`, `test_command_line`; test_api: `test_analytics_export` |
| FR-ANA-08 | Must | Yes | [pipeline/analytics.py](../pipeline/analytics.py): `data_label`, `csv_name`; [web/js/analytics.js](../web/js/analytics.js): `airportOption` | test_pipeline: `test_synthetic_label`; Browser check |
| FR-ANA-09 | Could | Yes | [web/js/analytics.js](../web/js/analytics.js): `loadDemo` | test_pipeline: `test_bundled_demo_report`; Browser check |
| FR-ANA-10 | Could | Yes | [web/js/app.js](../web/js/app.js): `loadHotspots`; [web/js/radar.js](../web/js/radar.js): `drawHotspots` | Browser check |

## AI commands (SRS 9)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-AI-01 | Must | Yes | [web/js/command.js](../web/js/command.js): `createCommandBar`, `remember`, `recall` | Browser check |
| FR-AI-02 | Must | Yes | [web/js/command.js](../web/js/command.js): `startListening`, `stopListening` | Browser check, with a simulated microphone; 12 real transcripts are in the evaluation |
| FR-AI-03 | Must | Yes | [web/js/command.js](../web/js/command.js): `context`; [ai/parser.py](../ai/parser.py): `read_request`; [server.py](../server.py): `read_json` | test_api: `test_bad_commands_return_400_and_are_not_logged`, `test_size_limits` |
| FR-AI-04 | Must | Yes | [ai/phraseology.py](../ai/phraseology.py): `normalise`, `apply_corrections` | test_phraseology: `test_phrases`, `test_normalising_twice_changes_nothing`; test_schema: `test_correction` |
| FR-AI-05 | Must | Yes | [ai/gemini.py](../ai/gemini.py): `request_body`, `Gemini`; [ai/config.py](../ai/config.py): `api_key`, `model` | test_gemini: `test_request`, `test_settings`, `test_prompt_file` |
| FR-AI-06 | Must | Yes | [ai/gemini.py](../ai/gemini.py): `request_body`, `rejects_mode`, `is_bad_key` | test_gemini: `test_field_rejection_leads_to_legacy_then_prompt_mode`, `test_working_mode_is_remembered`, `test_invalid_key_is_never_retried` |
| FR-AI-07 | Must | Yes | [ai/parser.py](../ai/parser.py): `parse_command`; [ai/gemini.py](../ai/gemini.py): `ask`, `exchange_before` | test_gemini: `test_rate_limit_falls_back_at_once`, `test_server_error_is_retried_once`, `test_timeout_falls_back_at_once`, `test_all_attempts_share_one_budget`, `test_rules_first_answers_without_gemini`, `test_rules_first_asks_gemini_for_the_rest` |
| FR-AI-08 | Must | Yes | [ai/rules.py](../ai/rules.py): `parse` | test_phraseology: `test_commands`, `test_callsign`, `test_anything_not_understood_is_reported` |
| FR-AI-09 | Must | Yes | [ai/schema.py](../ai/schema.py): `validate`, `target_level`, `check_heading`, `is_group`; [ai/parser.py](../ai/parser.py): `keep_callsign` | test_schema: `test_altitude_range_and_rounding`, `test_heading_must_be_the_one_said`, `test_callsign_that_was_not_said_asks`, `test_to_is_a_target_however_far`, `test_by_is_a_change`, `test_all_or_nothing`, `test_group_instructions_are_rejected`; test_gemini: `test_callsign_that_was_said_is_kept` |
| FR-AI-10 | Must | Yes | [ai/schema.py](../ai/schema.py): `check_altitude` | test_schema: `test_climb_below_and_descend_above_ask`, `test_same_level_and_maintain_are_not_contradictions` |
| FR-AI-11 | Must | Yes | [ai/phraseology.py](../ai/phraseology.py): `readback` | test_phraseology: `test_wording`, `test_official_telephony`; test_schema: `test_parser_text_never_reaches_the_controller` |
| FR-AI-12 | Must | Yes | [web/js/conflict.js](../web/js/conflict.js): `newConflicts`; [web/js/command.js](../web/js/command.js): `check`, `settleWarning` | conflict.test.js: “FR-AI-12: only conflicts that the instruction would add…”; Browser check |
| FR-AI-13 | Must | Yes | [web/js/command.js](../web/js/command.js): `toInstruction`, `execute`; [web/js/sim.js](../web/js/sim.js): `instruct`, `turn` | conflict.test.js: “FR-AI-13: a forced turn direction…”; Browser check |
| FR-AI-14 | Must | Yes | [web/js/command.js](../web/js/command.js): `show`, `showAnswer`, `sourceLabel` | Browser check |
| FR-AI-15 | Should | Yes | [web/js/command.js](../web/js/command.js): `speak` | Browser check |
| FR-AI-16 | Could | Yes | [web/js/command.js](../web/js/command.js): `createClarifier` | command.test.js: all 10 tests |
| FR-AI-17 | Must | Yes | [pipeline/db.py](../pipeline/db.py): `save_command`, `count_commands`; [ai/parser.py](../ai/parser.py): `handle`, `status` | test_api: `test_command_answer_and_log`, `test_ai_status` |
| FR-AI-18 | Must | Yes | [web/js/command.js](../web/js/command.js): `refuse`; [ai/parser.py](../ai/parser.py): `refuse_live` | test_api: `test_live_mode_is_refused_and_not_logged`; Browser check |

## Public mode (SRS 10.4)

| Requirement | Priority | Implemented | File and function | Checked by |
| --- | --- | --- | --- | --- |
| FR-PUB-01 | Must | Yes | [server.py](../server.py): `main`; [pipeline/config.py](../pipeline/config.py): `PUBLIC_HOST`, `PUBLIC_PORT`, `public` | test_public: `test_port_and_address_from_the_environment`, `test_laptop_mode_has_none_of_this` |
| FR-PUB-02 | Must | Yes | [public.py](../public.py): `client_key`; [pipeline/config.py](../pipeline/config.py): `CLIENT_IP_HEADER` | test_public: `test_the_client_address`, `test_a_forged_forwarded_address_does_not_avoid_the_limit`, `test_made_up_addresses_do_not_fill_the_memory` |
| FR-PUB-03 | Must | Yes | [public.py](../public.py): `reset_database`, `make_demo_data`, `holds_own_data` | test_public: `test_analytics_wait_for_the_demo_data`, `test_restart_clears_public_data_only`, `test_recordings_are_never_deleted`, `test_database_from_before_the_session_column` |
| FR-PUB-04 | Must | Yes | [server.py](../server.py): `main`, `read_report`; [public.py](../public.py): `report`, `read_only` | test_public: `test_recording_is_refused`, `test_analytics_cannot_write`, `test_analytics_wait_for_the_demo_data` |
| FR-PUB-05 | Must | Yes | [public.py](../public.py): `Limiter`; [server.py](../server.py): `over_limit` | test_public: `test_ten_commands_per_minute`, `test_hundred_commands_per_day`, `test_twenty_live_requests_per_minute_for_both_feeds_together`, `test_retry_after_header` |
| FR-PUB-06 | Must | Yes | [ai/gemini.py](../ai/gemini.py): `budget_used_up`, `_count_request`; [ai/config.py](../ai/config.py): `daily_budget`; [web/js/command.js](../web/js/command.js): `sourceLabel` | test_public: `test_budget_counts_requests_and_then_the_rules_answer`, `test_retries_count_too`, `test_budget_starts_again_each_day`, `test_ai_can_be_switched_off`; Browser check (wording on the card) |
| FR-PUB-07 | Must | Yes | [public.py](../public.py): `read_session`; [server.py](../server.py): `run_command`, `log_message`; [pipeline/db.py](../pipeline/db.py): `save_command`, `save_outcome`; [web/js/site.js](../web/js/site.js): `sessionId` | test_public: `test_no_address_is_stored_or_logged`, `test_a_session_is_needed`, `test_outcome_needs_the_same_session` |
| FR-PUB-08 | Must | Yes | [public.py](../public.py): `feed_query`, `feed`; [web/js/live.js](../web/js/live.js): `requestPublic` | test_public: `test_only_listed_airports`, `test_every_airport_is_asked_for_the_largest_range`, `test_visitors_share_one_request`, `test_a_failure_is_shared_for_a_moment` |
| FR-PUB-09 | Must | Yes | [server.py](../server.py): `end_headers`, `setup`, `process_request`; [pipeline/config.py](../pipeline/config.py): `SECURITY_HEADERS` | test_public: `test_security_headers_on_every_answer`, `test_pages_fit_the_policy`, `test_a_silent_connection_is_closed`, `test_connection_cap` |
| FR-PUB-10 | Must | Yes | [web/js/site.js](../web/js/site.js): `addPrivacyNotice`; [public.py](../public.py): `_public_page` | test_public: `test_pages_fit_the_policy`; Browser check |
| FR-PUB-11 | Must | Yes | [web/js/site.js](../web/js/site.js): `request`, `timeout` | Browser check |

## Quality requirements (SRS 12)

Measured on a laptop with an Intel i7-1165G7, Windows 11 and Chrome 159.

| Requirement | Result | Measured | File and function | Checked by |
| --- | --- | --- | --- | --- |
| NFR-PER-01 | Met | 60 fps with 30 simulated aircraft, 59.3 with 150 live (95% of frames within 16.9 ms) | [web/js/radar.js](../web/js/radar.js): `draw`; [web/js/app.js](../web/js/app.js): `frame` | Measured in Chrome |
| NFR-PER-02 | Met | 150 aircraft, full cycle with resolutions: live settings 1.2 ms (p95 3.1), widest live settings in Node 8.5 ms (p95 15.1). Before Phase 10 the widest settings took 24 ms (p95 48) | [web/js/conflict.js](../web/js/conflict.js): `cannotMeet`, `analyse` | Measured in Chrome and Node |
| NFR-PER-03 | Target amended | Rules: p95 10.7 ms with the database write (one of 321 took 52 ms). Gemini 3.5: p95 2.8 to 4.3 s rules-first, 3.9 to 6.0 s gemini-first, so the original 3 s is not met | [ai/parser.py](../ai/parser.py): `handle`; [ai/gemini.py](../ai/gemini.py): `ask` | Measured; ai/evals/report.md |
| NFR-PER-04 | Met | 219,057 positions: median 1.2 s, slowest of 30 runs 1.8 s. With another benchmark running at the same time it reached 2.9 s | [pipeline/analytics.py](../pipeline/analytics.py): `build_report` | Measured |
| NFR-PER-05 | Met | 5.2 to 6.6 s | [pipeline/seed_demo.py](../pipeline/seed_demo.py): `seed` | Measured |
| NFR-SEC-01 | Met | Real key not found in any page, script, API answer, server log, database or git object | [ai/gemini.py](../ai/gemini.py): `exchange`; [pipeline/config.py](../pipeline/config.py): `env` | test_api: `test_secrets_stay_out_of_logs_and_answers`; test_gemini: `test_reply_that_quotes_the_key_is_not_logged`, `test_key_does_not_follow_a_redirect` |
| NFR-SEC-02 | Met | 0 unsafe executions in 107 + 15 cases on Gemini 3.1. Prompt version 5 has not been run on 3.5 yet | [ai/schema.py](../ai/schema.py): `validate` | test_schema: `test_never_runs`, `test_all_or_nothing`; ai/evals/report.md |
| NFR-SEC-03 | Met | 4 injection cases, none runs | [ai/parser.py](../ai/parser.py): `build_prompt`; [ai/gemini.py](../ai/gemini.py): `request_body` | test_gemini: `test_transcript_is_inside_delimiters`, `test_transcript_cannot_close_its_delimiter`, `test_obedient_model_cannot_pass_the_guardrails` |
| NFR-SEC-04 | Met | 300 characters, 16 KB, 127.0.0.1 outside public mode | [ai/parser.py](../ai/parser.py): `read_request`; [server.py](../server.py): `read_json`, `read_numbers`; [pipeline/config.py](../pipeline/config.py): `HOST` | test_api: `test_size_limits`, `test_bad_parameters_return_400`, `test_analytics_bad_parameters` |
| NFR-SEC-05 | Met | No innerHTML or similar call in web/ | [web/js/app.js](../web/js/app.js): `element`; [web/js/analytics.js](../web/js/analytics.js): `element` | Source scan |
| NFR-REL-01 | Met | HTTP 429, no network and damaged records each give a status message | [pipeline/collector.py](../pipeline/collector.py): `Collector`; [web/js/live.js](../web/js/live.js): `request` | test_pipeline: `test_keeps_running_through_errors`, `test_damaged_items_are_counted_not_fatal`; Browser check |
| NFR-REL-02 | Met | 8 s budget holds even for a slow trickle of bytes | [ai/gemini.py](../ai/gemini.py): `exchange_before`; [ai/parser.py](../ai/parser.py): `parse_command` | test_gemini: `test_timeout_falls_back_at_once`, `test_slow_trickle_does_not_extend_the_budget`, `test_no_connection` |
| NFR-REL-03 | Met | Fixed seed, temperature 0, cached answers | [pipeline/seed_demo.py](../pipeline/seed_demo.py): `seed`; [ai/evals/run.py](../ai/evals/run.py): `CachedGemini` | test_pipeline: `test_same_seed_gives_the_same_data_and_replaces_it`; test_schema: `test_second_run_uses_the_cache` |
| NFR-USE-01 | Met | No text under 13 px and no control under 40 px on either page. Phase 10 added keyboard selection of aircraft and took hundreds of map cells out of the Tab order | [web/style.css](../web/style.css): `focus-visible`; [web/js/app.js](../web/js/app.js): `selectNext`; [web/js/analytics.js](../web/js/analytics.js): `addTip` | Measured in Chrome, with a keyboard walk through both pages |
| NFR-USE-02 | Met | Chart pair: colour-blind difference (OKLab, x100) 27.5, needs 8. Radar colours: 6.5 at worst, always with a badge, countdown or LOSS label. No sweep with reduced motion | [web/style.css](../web/style.css): `traffic`; [web/js/radar.js](../web/js/radar.js): `drawConflict`, `drawSweep` | Palette script; Browser check |
| NFR-POR-01 | Partly checked | Python tests and server pass on Windows 11 (3.10, 3.11) and Ubuntu 24.04 (3.12). Not tried on macOS | all Python files | All Python suites |
| NFR-MNT-01 | Met | Every file has a header; every code and test file cites an ID | all files | Source scan |
| NFR-MNT-02 | Met | Settings are in the three config files | [pipeline/config.py](../pipeline/config.py): `AIRPORTS`; [ai/config.py](../ai/config.py): `PROMPT_VERSION`; [web/js/config.js](../web/js/config.js): `AIRPORTS` | test_schema: `test_limits_match_the_browser` |
| NFR-OBS-01 | Met | Source, model, prompt version, latency and fallback reason in every row | [pipeline/db.py](../pipeline/db.py): `save_command`; [ai/parser.py](../ai/parser.py): `handle` | test_gemini: `test_every_command_is_logged_with_its_source` |
