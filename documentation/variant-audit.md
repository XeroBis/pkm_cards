# Print variant audit

Audit of all 200 saved HTML files under `DATA/`. Found 120 distinct versioned scan IDs plus the unversioned Standard print. Before this change, 8 versioned types were supported and 112 were skipped. All observed types are now supported; this inventory is limited to the saved HTML, not every print ever published.

The importer maps scan URL version IDs, not badge text. Source labels below are captured verbatim (the English grids often use French badge labels too). Standard has no version ID; plain Reverse uses ID 2 and its badge is `card_reverse.svg` rather than a numbered version PNG. Standard uses `card_normale.svg`. Counts are badge occurrences and distinct HTML files, not unique cards or ownership quantities. English/French copies are counted separately.

Existing Standard/Reverse/ball types keep their display order. Additional prints follow by source ID. Each has an English display label, a unique badge (`HC` for Holo Cosmos, `V` plus the source ID for other added types), and the original Pokécardex badge downloaded by the `download_variant_icons` refresh step. All 121 supported types have image URLs in the saved HTML: two SVGs (Standard/Reverse) and 119 numbered PNGs. Variant existence and per-language scans come only from each card's source HTML. Refresh the catalog to import these rows and download scans; no schema migration is required.

| Source ID | Source label | App type | Badge occurrences | HTML files | Previously supported |
|---|---|---|---:|---:|---|
| 2 | Reverse | `reverse` | 0 | 0 | Yes |
| 7 | Winner (Promo) | `winner_promo` | 2 | 2 | No |
| 12 | Tampon (League) | `stamp_league` | 30 | 8 | No |
| 13 | Tampon (Professor Program) | `stamp_professor_program` | 66 | 38 | No |
| 21 | Tampon (Regional Championships) | `stamp_regional_championships` | 38 | 38 | No |
| 23 | Tampon (Pokemon Day) | `stamp_pokemon_day` | 10 | 8 | No |
| 33 | Tampon (League Cup) | `stamp_league_cup` | 2 | 2 | No |
| 34 | Tampon (EUIC) | `stamp_euic` | 10 | 10 | No |
| 35 | Tampon (OCIC) | `stamp_ocic` | 2 | 2 | No |
| 36 | Tampon (LAIC) | `stamp_laic` | 8 | 8 | No |
| 37 | Tampon (NAIC) | `stamp_naic` | 10 | 10 | No |
| 38 | Holo Mirage | `holo_mirage` | 18 | 6 | No |
| 39 | Holo Cosmos | `holo_cosmos` | 445 | 68 | No |
| 48 | Non Holo | `non_holo` | 316 | 62 | No |
| 49 | Tampon (Pokémon TCG Gym) | `stamp_pokemon_tcg_gym` | 96 | 26 | No |
| 51 | Erreur texte (Avant Errata) | `text_error_before_errata` | 2 | 2 | No |
| 55 | Staff (Regional Championships) | `staff_regional_championships` | 38 | 38 | No |
| 56 | Staff (PreRelease) | `staff_prerelease` | 152 | 6 | No |
| 63 | Staff (League Cup) | `staff_league_cup` | 2 | 2 | No |
| 64 | Staff (EUIC) | `staff_euic` | 10 | 10 | No |
| 65 | Staff (OCIC) | `staff_ocic` | 2 | 2 | No |
| 66 | Staff (LAIC) | `staff_laic` | 8 | 8 | No |
| 67 | Staff (NAIC) | `staff_naic` | 10 | 10 | No |
| 68 | Holo Miroir | `holo_mirror` | 54 | 2 | No |
| 71 | Holo Cracked Ice | `holo_cracked_ice` | 18 | 8 | No |
| 74 | Holo Sheen | `holo_sheen` | 54 | 2 | No |
| 77 | 1ère Place (League Challenge) | `1st_place_league_challenge` | 2 | 2 | No |
| 78 | 2ème Place (League Challenge) | `2nd_place_league_challenge` | 2 | 2 | No |
| 79 | 3ème Place (League Challenge) | `3rd_place_league_challenge` | 2 | 2 | No |
| 80 | 4ème Place (League Challenge) | `4th_place_league_challenge` | 2 | 2 | No |
| 81 | Holo Water Web | `holo_water_web` | 4 | 2 | No |
| 82 | Top 8 (EUIC) | `top_8_euic` | 10 | 10 | No |
| 83 | Top 8 (OCIC) | `top_8_ocic` | 2 | 2 | No |
| 84 | Top 8 (LAIC) | `top_8_laic` | 8 | 8 | No |
| 85 | Top 8 (NAIC) | `top_8_naic` | 10 | 10 | No |
| 86 | Champion (EUIC) | `champion_euic` | 10 | 10 | No |
| 87 | Champion (OCIC) | `champion_ocic` | 2 | 2 | No |
| 88 | Champion (LAIC) | `champion_laic` | 8 | 8 | No |
| 89 | Champion (NAIC) | `champion_naic` | 10 | 10 | No |
| 90 | Holo Sequin | `holo_sequin` | 12 | 2 | No |
| 94 | Reverse (Pokéball) | `reverse_pokeball` | 588 | 8 | Yes |
| 97 | Tampon (GameStop) | `stamp_gamestop` | 38 | 38 | No |
| 98 | Tampon (EB Games) | `stamp_eb_games` | 36 | 36 | No |
| 101 | Tampon (25 ans) | `stamp_25th_anniversary` | 2 | 2 | No |
| 102 | Tampon (Play! Pokémon) | `stamp_play_pokemon` | 72 | 20 | No |
| 104 | Métamorph Sticker | `ditto_sticker` | 6 | 2 | No |
| 105 | Avec code POGO | `with_pogo_code` | 2 | 2 | No |
| 107 | Tampon (Pokémon Center) | `stamp_pokemon_center` | 44 | 8 | No |
| 110 | Tampon (Les Machins de Mashynn) | `stamp_iono_s_gadgets` | 2 | 2 | No |
| 111 | Métal | `metal` | 8 | 6 | No |
| 112 | Champion (Professor Program) | `champion_professor_program` | 12 | 10 | No |
| 113 | Top 8 (Professor Program) | `top_8_professor_program` | 12 | 10 | No |
| 114 | Staff (Professor Program) | `staff_professor_program` | 12 | 10 | No |
| 115 | Worlds (Staff) | `worlds_staff` | 8 | 4 | No |
| 116 | Worlds (Top Thirty-Two) | `worlds_top_thirty_two` | 8 | 4 | No |
| 117 | Worlds (Top Sixteen) | `worlds_top_sixteen` | 8 | 4 | No |
| 118 | Worlds (Quarter Finalist) | `worlds_quarter_finalist` | 8 | 4 | No |
| 119 | Worlds (Semi-Finalist) | `worlds_semi_finalist` | 8 | 4 | No |
| 120 | Worlds (Finalist) | `worlds_finalist` | 8 | 4 | No |
| 121 | Worlds (Champion) | `worlds_champion` | 8 | 4 | No |
| 122 | Tampon (Asia ChampionShip series) | `stamp_asia_championship_series` | 6 | 6 | No |
| 123 | Tampon (Pokemon Ensemble) | `stamp_pokemon_together` | 4 | 2 | No |
| 124 | Top 8 (Championships Hong-Kong-EN) | `top_8_championships_hong_kong_en` | 2 | 2 | No |
| 125 | Champion (Championships Hong-Kong-EN) | `champion_championships_hong_kong_en` | 2 | 2 | No |
| 126 | Staff (Championships Hong-Kong-EN) | `staff_championships_hong_kong_en` | 2 | 2 | No |
| 127 | Tampon (Championships Hong-Kong-EN) | `stamp_championships_hong_kong_en` | 6 | 6 | No |
| 128 | Tampon (Championships Malaysia) | `stamp_championships_malaysia` | 6 | 6 | No |
| 129 | Tampon (Championships Singapore) | `stamp_championships_singapore` | 6 | 6 | No |
| 130 | Tampon (Championships Philippines) | `stamp_championships_philippines` | 6 | 6 | No |
| 131 | Staff (Championships Malaysia) | `staff_championships_malaysia` | 2 | 2 | No |
| 132 | Staff (Championships Singapore) | `staff_championships_singapore` | 2 | 2 | No |
| 133 | Staff (Championships Philippines) | `staff_championships_philippines` | 2 | 2 | No |
| 134 | Top 8 (Championships Malaysia) | `top_8_championships_malaysia` | 2 | 2 | No |
| 135 | Top 8 (Championships Singapore) | `top_8_championships_singapore` | 2 | 2 | No |
| 136 | Top 8 (Championships Philippines) | `top_8_championships_philippines` | 2 | 2 | No |
| 137 | Champion (Championships Malaysia) | `champion_championships_malaysia` | 2 | 2 | No |
| 138 | Champion (Championships Singapore) | `champion_championships_singapore` | 2 | 2 | No |
| 139 | Champion (Championships Philippines) | `champion_championships_philippines` | 2 | 2 | No |
| 140 | Tampon (Philippines League Regional) | `stamp_philippines_league_regional` | 4 | 2 | No |
| 141 | Tampon (Singapour League Regional) | `stamp_singapore_league_regional` | 4 | 2 | No |
| 142 | Tampon (Pokémon TCG Beginner's Session) | `stamp_pokemon_tcg_beginner_s_session` | 6 | 2 | No |
| 150 | Holo Acid Wash | `holo_acid_wash` | 12 | 2 | No |
| 151 | Tampon (Malaysia League Regional) | `stamp_malaysia_league_regional` | 4 | 2 | No |
| 152 | Tampon (Hong-Kong-EN League Regional) | `stamp_hong_kong_en_league_regional` | 4 | 2 | No |
| 153 | Holo Ligne | `holo_line` | 24 | 10 | No |
| 154 | Holo Étoile | `holo_star` | 10 | 6 | No |
| 159 | Tampon (logo extension) | `stamp_set_logo` | 174 | 56 | No |
| 177 | Sans tampon | `without_stamp` | 2 | 2 | No |
| 178 | Holo Confetti | `holo_confetti` | 4 | 4 | No |
| 179 | Tampon (EB Games Canada) | `stamp_eb_games_canada` | 6 | 6 | No |
| 181 | Cosmos Reverse | `cosmos_reverse` | 26 | 10 | No |
| 183 | Tampon (World Championships 2024) | `stamp_world_championships_2024` | 2 | 2 | No |
| 184 | Tampon (7-Eleven) | `stamp_7_eleven` | 2 | 2 | No |
| 185 | Tampon (Rain City Showcase) | `stamp_rain_city_showcase` | 2 | 2 | No |
| 186 | Tampon (Premier Ball League) | `stamp_premier_ball_league` | 8 | 6 | No |
| 187 | Tampon (Great Ball League) | `stamp_great_ball_league` | 16 | 14 | No |
| 188 | Tampon (Ultra Ball League) | `stamp_ultra_ball_league` | 16 | 14 | No |
| 189 | Tampon (Horizons The Series) | `stamp_horizons_the_series` | 8 | 4 | No |
| 190 | Tampon (Premier Ball League Judge) | `stamp_premier_ball_league_judge` | 4 | 4 | No |
| 191 | Description alternative du Pokédex | `alternative_pokedex_description` | 2 | 2 | No |
| 193 | Rareté Double Étoiles Jaunes (Illustration Spéciale Rare) | `yellow_double_star_rarity_special_illustration_rare` | 4 | 2 | No |
| 197 | Reverse (Masterball) | `reverse_masterball` | 422 | 6 | Yes |
| 203 | Tampon (Master Ball League) | `stamp_master_ball_league` | 8 | 8 | No |
| 204 | Tampon (Master Ball League Judge) | `stamp_master_ball_league_judge` | 4 | 4 | No |
| 205 | Top 4 (Professor Program) | `top_4_professor_program` | 6 | 6 | No |
| 206 | Tampon (Merci) | `stamp_thank_you` | 12 | 2 | No |
| 208 | Tampon (logo extension droite) | `stamp_set_logo_right` | 2 | 2 | No |
| 209 | Tampon (logo extension gauche) | `stamp_set_logo_left` | 2 | 2 | No |
| 210 | Tampon (Asia Promo) | `stamp_asia_promo` | 2 | 2 | No |
| 211 | Tampon (Trick or Trade) | `stamp_trick_or_trade` | 8 | 4 | No |
| 212 | Signature dorée | `gold_signature` | 12 | 3 | No |
| 214 | Reverse (Copain Ball) | `reverse_friendball` | 46 | 2 | Yes |
| 215 | Reverse (Love Ball) | `reverse_loveball` | 50 | 2 | Yes |
| 216 | Reverse (Sombre Ball) | `reverse_duskball` | 52 | 2 | Yes |
| 217 | Reverse (Rapide Ball) | `reverse_quickball` | 44 | 2 | Yes |
| 218 | Reverse (Rocket) | `reverse_rocketball` | 20 | 2 | Yes |
| 220 | Finaliste (Professor Program) | `finalist_professor_program` | 4 | 4 | No |
| 221 | Tampon (Fossil Museum) | `stamp_fossil_museum` | 2 | 2 | No |
| 224 | Tampon (PokémonXP) | `stamp_pokemonxp` | 2 | 2 | No |
| 229 | Tampon (Quel est ton préféré ?) | `stamp_what_s_your_favorite` | 6 | 2 | No |

Variant badge availability: saved HTML references are not a guarantee of CDN availability (the former `version_220.png` reference, Finalist Professor Program, returned 404 and has been removed from the HTML). The variant-symbol step keeps successful downloads and reports `variant_icons_unavailable` filenames without aborting the full refresh. Originals are retried on subsequent runs; missing files receive a neutral source-ID SVG fallback from the public badge endpoint with `Cache-Control: no-store`. Fallbacks are never written as downloaded originals.

The variant-symbol refresh follows the current saved HTML rather than requiring every historically known variant: removing an image reference skips that download without failing the step or deleting existing cached assets.
