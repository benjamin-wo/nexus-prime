import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";

import { api, type Watchlist } from "../api";
import { PriceWhen } from "../components/PriceWhen";
import { Button, Row, RowList, Section } from "../components/ui";
import { formatPercent, formatShortDate } from "../format";
import { livePolling } from "../prices";

import "./invest.css";

const usd = (amount: string) => Number(amount).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Stocks the user follows without holding them: prices, levels and news are kept
 * for them as for holdings. */
export function WatchlistPage() {
  const client = useQueryClient();
  const list = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => api<Watchlist>("/investments/watchlist"),
    // Every minute while any price is live and the page is in view.
    refetchInterval: (query) =>
      livePolling(query.state.data?.stocks.some((s) => s.price_kind === "live") ? "live" : null),
  });
  const [symbol, setSymbol] = useState("");
  const [error, setError] = useState<string | null>(null);
  const refresh = () => void client.invalidateQueries({ queryKey: ["watchlist"] });

  async function add(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api("/investments/watchlist", { method: "POST", body: { symbol: symbol.trim() } });
      setSymbol("");
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't add that");
    }
  }

  async function remove(ticker: string) {
    await api(`/investments/watchlist/${ticker}`, { method: "DELETE" }).catch(() => undefined);
    refresh();
  }

  const stocks = list.data?.stocks ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Watchlist</h1>
          <p className="muted">Stocks you follow. Open one for its levels, earnings date and news.</p>
        </div>
      </div>
      <Section
        id="watching"
        title="Watching"
        action={list.data && !list.data.prices ? <span className="caption">Prices aren't set up</span> : undefined}
      >
        {list.isLoading && <p className="state">Loading…</p>}
        {list.data && stocks.length === 0 && <p className="empty-line">Nothing on your watchlist yet. Add a ticker below.</p>}
        {stocks.length > 0 && (
          <RowList aria-label="Watched stocks">
            {stocks.map((s) => (
              <Row
                key={s.symbol}
                title={
                  <>
                    <Link to={`/investment/stocks/${s.symbol}`}>
                      <strong className="watch-ticker">{s.symbol}</strong>
                    </Link>
                    {s.price && (
                      <>
                        {" "}
                        · USD {usd(s.price)}
                        {s.day_percent !== null && (
                          <span className={Number(s.day_percent) > 0 ? "up" : Number(s.day_percent) < 0 ? "down" : undefined}>
                            {" "}
                            {formatPercent(s.day_percent)}
                          </span>
                        )}
                      </>
                    )}
                  </>
                }
                sub={
                  s.price_day ? (
                    <PriceWhen kind={s.price_kind} at={s.price_at} day={s.price_day}>
                      {s.earnings && `earnings ${formatShortDate(s.earnings.day, "UTC")}`}
                    </PriceWhen>
                  ) : (
                    <>Price coming{s.earnings && ` · earnings ${formatShortDate(s.earnings.day, "UTC")}`}</>
                  )
                }
                actions={
                  <Button variant="text" className="watch-remove" size="sm" onClick={() => void remove(s.symbol)} aria-label={`Stop watching ${s.symbol}`}>
                    Remove
                  </Button>
                }
              />
            ))}
          </RowList>
        )}
        <form className="quick add-holding" onSubmit={add} aria-label="Watch a stock">
          <label className="field">
            Ticker
            <input className="input" value={symbol} maxLength={12} onChange={(e) => setSymbol(e.target.value)} required />
          </label>
          <Button type="submit" variant="secondary">
            Watch
          </Button>
        </form>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
      </Section>
    </>
  );
}
