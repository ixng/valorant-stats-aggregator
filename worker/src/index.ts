// A read-only API over the aggregates pushed from the local pipeline.
//
// This Worker holds no credentials and calls no third-party service. It reads
// the tables in D1 that export_d1.py fills with derived totals only: no
// per-match rows and no other players' data.
//
// Ratios are computed here rather than stored, for the same reason the local
// database stores raw sums: a stored percentage cannot be re-aggregated.
//
// Every stats route takes ?season=. Without it the latest act is shown, since a
// figure averaged over every act describes no period of time; ?season=all asks
// for that average explicitly. Every response names the act it covers.
//
// Not served, on purpose: match-by-match lines and arbitrary date ranges. Both
// need one row per match, and only sums are published.

interface D1Result<T> {
  results: T[];
}

interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  all<T>(): Promise<D1Result<T>>;
  first<T>(): Promise<T | null>;
}

interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

interface Env {
  DB: D1Database;
}

interface Totals {
  account: string;
  season: string;
  split_kind: string;
  split_value: string;
  split_detail: string;
  position: number;
  matches: number;
  wins: number;
  kills: number;
  deaths: number;
  assists: number;
  score: number;
  damage: number;
  damage_received: number;
  kast_rounds: number;
  aces: number;
  flawless_rounds: number;
  headshots: number;
  bodyshots: number;
  legshots: number;
  first_bloods: number;
  rounds: number;
}

interface Side {
  side: string;
  rounds: number;
  rounds_won: number;
  kills: number;
  deaths: number;
  assists: number;
  score: number;
  damage: number;
  damage_received: number;
  kast_rounds: number;
  headshots: number;
  bodyshots: number;
  legshots: number;
}

interface Weapon {
  weapon: string;
  weapon_type: string;
  kills: number;
  rounds: number;
  rounds_won: number;
  round_kills: number;
  damage: number;
}

interface Standing {
  current_tier_id: number;
  current_tier: string;
  peak_tier_id: number;
  peak_tier: string;
  level: number | null;
}

interface Season {
  season: string;
  matches: number;
  first_played: string;
  last_played: string;
}

// How the season column stores "every act", and how a caller asks for it.
const EVERY_ACT = "";
const ALL = "all";

// Each is a route, /stats/{account}/{split}; overall is the bare /stats/{account}.
// The first six read totals; side and weapon have tables of their own.
const SPLITS = ["overall", "agent", "role", "map", "month", "act", "agent-map", "side", "weapon"];

// Kept identical to stats.BEST_MAP_MIN_MATCHES in the Python.
const BEST_MAP_MIN_MATCHES = 5;

const HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "public, max-age=300",
  // Public read-only data, so any page may fetch it. This is what lets a
  // dashboard on another origin call the API from the browser.
  "access-control-allow-origin": "*",
};

// null for an undefined ratio, never Infinity or NaN: a match with no deaths is
// the best possible result, and 0 would state the opposite.
function ratio(numerator: number, denominator: number): number | null {
  return denominator === 0 ? null : numerator / denominator;
}

// Kept identical to stats.derive in the Python. Full precision: rounding is the
// caller's job, the same decision the rest of the project makes.
function derive(totals: Totals) {
  const shots = totals.headshots + totals.bodyshots + totals.legshots;
  return {
    split: totals.split_value || null,
    matches: totals.matches,
    wins: totals.wins,
    win_rate: ratio(100 * totals.wins, totals.matches),
    kd: ratio(totals.kills, totals.deaths),
    acs: ratio(totals.score, totals.rounds),
    adr: ratio(totals.damage, totals.rounds),
    dd_delta: ratio(totals.damage - totals.damage_received, totals.rounds),
    kast: ratio(100 * totals.kast_rounds, totals.rounds),
    hs_percent: ratio(100 * totals.headshots, shots),
    kills: totals.kills,
    deaths: totals.deaths,
    assists: totals.assists,
    first_bloods: totals.first_bloods,
    aces: totals.aces,
    flawless_rounds: totals.flawless_rounds,
    rounds: totals.rounds,
    damage: totals.damage,
    damage_received: totals.damage_received,
    kast_rounds: totals.kast_rounds,
    headshots: totals.headshots,
    bodyshots: totals.bodyshots,
    legshots: totals.legshots,
  };
}

// Kept identical to stats.derive_side. Every rate is per round.
function deriveSide(totals: Side) {
  const shots = totals.headshots + totals.bodyshots + totals.legshots;
  const rounds = totals.rounds;
  return {
    side: totals.side,
    rounds,
    rounds_won: totals.rounds_won,
    round_win_rate: ratio(100 * totals.rounds_won, rounds),
    kd: ratio(totals.kills, totals.deaths),
    acs: ratio(totals.score, rounds),
    adr: ratio(totals.damage, rounds),
    dd_delta: ratio(totals.damage - totals.damage_received, rounds),
    kast: ratio(100 * totals.kast_rounds, rounds),
    hs_percent: ratio(100 * totals.headshots, shots),
    kills: totals.kills,
    deaths: totals.deaths,
    assists: totals.assists,
    damage: totals.damage,
    damage_received: totals.damage_received,
    kast_rounds: totals.kast_rounds,
    headshots: totals.headshots,
    bodyshots: totals.bodyshots,
    legshots: totals.legshots,
  };
}

// Kept identical to stats.derive_weapon. allKills is every weapon's kills in
// the same view, for the share.
function deriveWeapon(totals: Weapon, allKills: number) {
  return {
    weapon: totals.weapon,
    weapon_type: totals.weapon_type,
    kills: totals.kills,
    kill_share: ratio(100 * totals.kills, allKills),
    rounds: totals.rounds,
    rounds_won: totals.rounds_won,
    round_win_rate: ratio(100 * totals.rounds_won, totals.rounds),
    kpr: ratio(totals.round_kills, totals.rounds),
    adr: ratio(totals.damage, totals.rounds),
    round_kills: totals.round_kills,
    damage: totals.damage,
  };
}

// True when key a ranks above key b, comparing element by element as Python
// compares tuples.
function ranksAbove(a: number[], b: number[]): boolean {
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) {
      return a[i] > b[i];
    }
  }
  return false;
}

// Kept identical to stats.best_map: the highest win rate among maps with at
// least BEST_MAP_MIN_MATCHES matches, ties to more matches, then the higher K/D,
// no deaths ranking above any K/D. Rows arrive most played first, and as with
// Python's max a full tie keeps the first. null when no map qualifies.
function bestMap(maps: Totals[]): string | null {
  let best: Totals | null = null;
  let bestKey: number[] = [];
  for (const row of maps) {
    if (row.matches < BEST_MAP_MIN_MATCHES) {
      continue;
    }
    const kd = row.deaths === 0 ? Infinity : row.kills / row.deaths;
    const key = [(100 * row.wins) / row.matches, row.matches, kd];
    if (best === null || ranksAbove(key, bestKey)) {
      best = row;
      bestKey = key;
    }
  }
  return best === null ? null : best.split_detail;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body, null, 2), { status, headers: HEADERS });
}

// Newest first. The order comes from when each act was played, since act
// codes do not sort as text.
async function seasons(env: Env): Promise<Season[]> {
  const result = await env.DB.prepare(
    "SELECT season, matches, first_played, last_played FROM seasons ORDER BY last_played DESC",
  ).all<Season>();
  return result.results;
}

async function rows(
  env: Env,
  account: string,
  season: string,
  splitKind: string,
): Promise<Totals[]> {
  // position is the order the local queries gave: most played first, and the
  // month and act trends oldest first.
  const result = await env.DB.prepare(
    "SELECT * FROM totals WHERE account = ? AND season = ? AND split_kind = ? " +
      "ORDER BY position, split_value, split_detail",
  )
    .bind(account, season, splitKind)
    .all<Totals>();
  return result.results;
}

async function sideRows(env: Env, account: string, season: string): Promise<Side[]> {
  const result = await env.DB.prepare(
    "SELECT * FROM sides WHERE account = ? AND season = ? ORDER BY side",
  )
    .bind(account, season)
    .all<Side>();
  return result.results;
}

async function weaponRows(env: Env, account: string, season: string): Promise<Weapon[]> {
  const result = await env.DB.prepare(
    "SELECT * FROM weapons WHERE account = ? AND season = ? ORDER BY position",
  )
    .bind(account, season)
    .all<Weapon>();
  return result.results;
}

// Each agent with its own totals, most played first, and its maps under it.
async function agentMaps(env: Env, account: string, season: string) {
  const [agents, pairs] = await Promise.all([
    rows(env, account, season, "agent"),
    rows(env, account, season, "agent-map"),
  ]);
  return agents.map((agent) => {
    const maps = pairs.filter((pair) => pair.split_value === agent.split_value);
    return {
      ...derive(agent),
      best_map: bestMap(maps),
      maps: maps.map((pair) => ({ ...derive(pair), split: pair.split_detail })),
    };
  });
}

// The stats for one split, or null when the account has nothing in that act.
async function splitStats(env: Env, account: string, season: string, splitKind: string) {
  if (splitKind === "side") {
    const found = await sideRows(env, account, season);
    return found.length === 0 ? null : found.map(deriveSide);
  }
  if (splitKind === "weapon") {
    const found = await weaponRows(env, account, season);
    const allKills = found.reduce((sum, row) => sum + row.kills, 0);
    return found.length === 0 ? null : found.map((row) => deriveWeapon(row, allKills));
  }
  if (splitKind === "agent-map") {
    const found = await agentMaps(env, account, season);
    return found.length === 0 ? null : found;
  }
  const found = await rows(env, account, season, splitKind);
  return found.length === 0 ? null : found.map(derive);
}

async function standing(env: Env, account: string, season: string): Promise<Standing | null> {
  return env.DB.prepare(
    "SELECT current_tier_id, current_tier, peak_tier_id, peak_tier, level " +
      "FROM standings WHERE account = ? AND season = ?",
  )
    .bind(account, season)
    .first<Standing>();
}

async function index(env: Env): Promise<Response> {
  const [accounts, acts] = await Promise.all([
    env.DB.prepare("SELECT DISTINCT account FROM totals ORDER BY account").all<{
      account: string;
    }>(),
    seasons(env),
  ]);

  return json({
    about: "Aggregated Valorant competitive stats, pushed from a local ingestion pipeline.",
    latest_season: acts[0]?.season ?? null,
    seasons: acts,
    accounts: accounts.results.map(({ account }) => {
      const base = `/stats/${encodeURIComponent(account)}`;
      return {
        account,
        overall: base,
        agents: `${base}/agent`,
        roles: `${base}/role`,
        maps: `${base}/map`,
        months: `${base}/month`,
        acts: `${base}/act`,
        agent_maps: `${base}/agent-map`,
        sides: `${base}/side`,
        weapons: `${base}/weapon`,
      };
    }),
    notes: {
      queue: "competitive only",
      season:
        "every stats route shows the latest act by default; add ?season=e11a5 for one act or ?season=all for every act combined",
      matches:
        "distinct matches in the overall view; in the agent, role and agent-map views, matches in which that agent or role was played",
      trends: "the month and act views run oldest first; months are UTC calendar months",
      best_map: `in the agent-map view, each agent's map with the highest win rate among maps played at least ${BEST_MAP_MIN_MATCHES} times, ties going to more matches then K/D; null if none qualifies`,
      sides: "attack and defence are per round, not per match, since a match is played on both",
      weapons:
        "kills and kill_share are kills made with the weapon; rounds, round_win_rate, kpr and adr cover the rounds it was carried in, counting every kill and all damage in them",
      rank: "per account only, on the overall view; the tier held going into the latest match in the act",
      not_published:
        "match-by-match lines and arbitrary date ranges: both need a row per match, and only sums are published",
    },
  });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const parts = url.pathname.split("/").filter((part) => part.length > 0);

    if (parts.length === 0) {
      return index(env);
    }

    if (parts[0] !== "stats" || parts.length < 2 || parts.length > 3) {
      return json({ error: "not found", try: "/" }, 404);
    }

    const account = decodeURIComponent(parts[1]);
    const splitKind = parts.length === 3 ? decodeURIComponent(parts[2]) : "overall";

    if (!SPLITS.includes(splitKind)) {
      return json(
        {
          error: `unknown split ${splitKind}`,
          expected: SPLITS.filter((split) => split !== "overall"),
        },
        404,
      );
    }

    const acts = await seasons(env);
    const asked = url.searchParams.get("season");
    let season: string;
    if (asked === null) {
      if (acts.length === 0) {
        return json({ error: "no data has been published", try: "/" }, 404);
      }
      season = acts[0].season;
    } else if (asked === ALL) {
      season = EVERY_ACT;
    } else if (acts.some((act) => act.season === asked)) {
      season = asked;
    } else {
      return json(
        {
          error: `unknown season ${asked}`,
          expected: [ALL, ...acts.map((act) => act.season)],
        },
        404,
      );
    }
    const seasonLabel = season === EVERY_ACT ? ALL : season;

    const stats = await splitStats(env, account, season, splitKind);
    if (stats === null) {
      return json(
        { error: `no data for ${account} in season ${seasonLabel}`, try: "/" },
        404,
      );
    }

    const body = {
      account,
      season: seasonLabel,
      split_kind: splitKind,
      stats,
    };
    if (splitKind !== "overall") {
      return json(body);
    }
    // No rank for "combined": a rank cannot be pooled across accounts.
    const rank = account === "combined" ? undefined : await standing(env, account, season);
    return json({ ...body, stats: body.stats[0], rank: rank ?? undefined });
  },
};
