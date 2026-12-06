-- The published aggregates, written by export_d1.py and replaced whole on
-- every export.
--
-- Raw sums, not ratios, for the same reason the local database stores them that
-- way: a stored percentage cannot be re-aggregated, and SQLite integer division
-- would have ruined it anyway. The Worker divides on the way out.
--
-- No per-match rows and no raw responses: the nine other players in each match
-- are not published.

-- One row per account, act and split.
CREATE TABLE IF NOT EXISTS totals (
  account         TEXT NOT NULL,  -- "combined", or "name#tag"
  season          TEXT NOT NULL,  -- "e11a5", or "" for every act
  split_kind      TEXT NOT NULL,  -- "overall", "agent", "map"
  split_value     TEXT NOT NULL,  -- "" for overall, else the agent or map name
  matches         INTEGER NOT NULL,
  wins            INTEGER NOT NULL,
  kills           INTEGER NOT NULL,
  deaths          INTEGER NOT NULL,
  assists         INTEGER NOT NULL,
  score           INTEGER NOT NULL,
  damage          INTEGER NOT NULL,
  damage_received INTEGER NOT NULL,
  headshots       INTEGER NOT NULL,
  bodyshots       INTEGER NOT NULL,
  legshots        INTEGER NOT NULL,
  first_bloods    INTEGER NOT NULL,
  rounds          INTEGER NOT NULL,
  PRIMARY KEY (account, season, split_kind, split_value)
);

-- Rank is neither a sum nor an average, so it has its own table rather than
-- columns in totals. One row per account and act; no combined row, since there
-- is no such thing as a combined rank.
CREATE TABLE IF NOT EXISTS standings (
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
CREATE TABLE IF NOT EXISTS seasons (
  season       TEXT NOT NULL PRIMARY KEY,
  matches      INTEGER NOT NULL,
  first_played TEXT NOT NULL,
  last_played  TEXT NOT NULL
);
