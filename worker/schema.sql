-- The published aggregates, written by export_d1.py.
--
-- Every export starts with this whole file, so each table is dropped and made
-- again before it is filled: nothing from an earlier export survives, and a
-- change here reaches D1 with the next export, with no separate migration.
--
-- Raw sums, not ratios, for the same reason the local database stores them that
-- way: a stored percentage cannot be re-aggregated, and SQLite integer division
-- would have ruined it anyway. The Worker divides on the way out.
--
-- No per-match rows and no raw responses: the nine other players in each match
-- are not published, and neither is any one match's line.

DROP TABLE IF EXISTS totals;
DROP TABLE IF EXISTS sides;
DROP TABLE IF EXISTS weapons;
DROP TABLE IF EXISTS standings;
DROP TABLE IF EXISTS seasons;

-- One row per account, act and split value.
CREATE TABLE totals (
  account         TEXT NOT NULL,  -- "combined", or "name#tag"
  season          TEXT NOT NULL,  -- "e11a5", or "" for every act
  split_kind      TEXT NOT NULL,  -- "overall", "agent", "role", "map", "month",
                                  -- "act" or "agent-map"
  split_value     TEXT NOT NULL,  -- "" for overall, else the agent, role, map,
                                  -- month ("2026-09") or act; the agent for agent-map
  split_detail    TEXT NOT NULL,  -- the map for agent-map, else "". Its own
                                  -- column, since KAY/O rules out a separator
  position        INTEGER NOT NULL, -- order within the split, as report.py shows
                                  -- it: most played first, trends oldest first
  matches         INTEGER NOT NULL,
  wins            INTEGER NOT NULL,
  kills           INTEGER NOT NULL,
  deaths          INTEGER NOT NULL,
  assists         INTEGER NOT NULL,
  score           INTEGER NOT NULL,
  damage          INTEGER NOT NULL,
  damage_received INTEGER NOT NULL,
  kast_rounds     INTEGER NOT NULL,
  aces            INTEGER NOT NULL,
  flawless_rounds INTEGER NOT NULL,
  headshots       INTEGER NOT NULL,
  bodyshots       INTEGER NOT NULL,
  legshots        INTEGER NOT NULL,
  first_bloods    INTEGER NOT NULL,
  rounds          INTEGER NOT NULL,
  PRIMARY KEY (account, season, split_kind, split_value, split_detail)
);

-- Attack and defence. Rounds are the unit, not matches, since a match is
-- played on both sides, so these are kept out of totals.
CREATE TABLE sides (
  account         TEXT NOT NULL,
  season          TEXT NOT NULL,  -- as in totals
  side            TEXT NOT NULL,  -- "attack" or "defence"
  rounds          INTEGER NOT NULL,
  rounds_won      INTEGER NOT NULL,
  kills           INTEGER NOT NULL,
  deaths          INTEGER NOT NULL,
  assists         INTEGER NOT NULL,
  score           INTEGER NOT NULL,
  damage          INTEGER NOT NULL,
  damage_received INTEGER NOT NULL,
  kast_rounds     INTEGER NOT NULL,
  headshots       INTEGER NOT NULL,
  bodyshots       INTEGER NOT NULL,
  legshots        INTEGER NOT NULL,
  PRIMARY KEY (account, season, side)
);

-- Kills made with each weapon, and the rounds it was carried in. Two different
-- counts, kept apart as db.weapon_stats keeps them.
CREATE TABLE weapons (
  account     TEXT NOT NULL,
  season      TEXT NOT NULL,      -- as in totals
  weapon      TEXT NOT NULL,
  weapon_type TEXT NOT NULL,
  position    INTEGER NOT NULL,   -- most kills first
  kills       INTEGER NOT NULL,   -- enemies killed with it
  rounds      INTEGER NOT NULL,   -- rounds carried; 0 for abilities
  rounds_won  INTEGER NOT NULL,
  round_kills INTEGER NOT NULL,   -- every kill in those rounds, any weapon
  damage      INTEGER NOT NULL,   -- all damage in those rounds
  PRIMARY KEY (account, season, weapon)
);

-- Rank is neither a sum nor an average, so it has its own table rather than
-- columns in totals. One row per account and act; no combined row, since there
-- is no such thing as a combined rank.
CREATE TABLE standings (
  account          TEXT NOT NULL,
  season           TEXT NOT NULL,  -- as in totals
  current_tier_id  INTEGER NOT NULL,
  current_tier     TEXT NOT NULL,  -- held going into the latest match in range
  peak_tier_id     INTEGER NOT NULL,
  peak_tier        TEXT NOT NULL,
  level            INTEGER,        -- NULL if the API sent no level in range
  PRIMARY KEY (account, season)
);

-- The acts with stored competitive matches. Act codes do not sort as text
-- ("e9a1" > "e11a5"), so the latest act is the one played most recently.
CREATE TABLE seasons (
  season       TEXT NOT NULL PRIMARY KEY,
  matches      INTEGER NOT NULL,
  first_played TEXT NOT NULL,
  last_played  TEXT NOT NULL
);
