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
  matches: number;
  wins: number;
  kills: number;
  deaths: number;
  assists: number;
  score: number;
  damage: number;
  damage_received: number;
  headshots: number;
  bodyshots: number;
  legshots: number;
  first_bloods: number;
  rounds: number;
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

const SPLITS = ["overall", "agent", "role", "map"];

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
    hs_percent: ratio(100 * totals.headshots, shots),
    kills: totals.kills,
    deaths: totals.deaths,
    assists: totals.assists,
    first_bloods: totals.first_bloods,
    rounds: totals.rounds,
    damage: totals.damage,
    damage_received: totals.damage_received,
    headshots: totals.headshots,
    bodyshots: totals.bodyshots,
    legshots: totals.legshots,
  };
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
  const result = await env.DB.prepare(
    "SELECT * FROM totals WHERE account = ? AND season = ? AND split_kind = ? " +
      "ORDER BY matches DESC, split_value",
  )
    .bind(account, season, splitKind)
    .all<Totals>();
  return result.results;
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
      };
    }),
    notes: {
      queue: "competitive only",
      season:
        "every stats route shows the latest act by default; add ?season=e11a5 for one act or ?season=all for every act combined",
      matches:
        "distinct matches in the overall view; in the agent and role views, matches in which that agent or role was played",
      rank: "per account only, on the overall view; the tier held going into the latest match in the act",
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

    const found = await rows(env, account, season, splitKind);
    if (found.length === 0) {
      return json(
        { error: `no data for ${account} in season ${seasonLabel}`, try: "/" },
        404,
      );
    }

    const body = {
      account,
      season: seasonLabel,
      split_kind: splitKind,
      stats: found.map(derive),
    };
    if (splitKind !== "overall") {
      return json(body);
    }
    // No rank for "combined": a rank cannot be pooled across accounts.
    const rank = account === "combined" ? undefined : await standing(env, account, season);
    return json({ ...body, stats: body.stats[0], rank: rank ?? undefined });
  },
};
