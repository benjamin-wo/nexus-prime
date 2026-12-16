import { useQuery } from "@tanstack/react-query";

import { type AllCardSpend, api, type CardSpend, type Me, type Money, type Wallet } from "../api";
import { Block } from "../components/Block";
import { LoadError } from "../components/LoadError";
import { Row, RowList } from "../components/ui";
import { formatMoney } from "../format";
import { type MonthKey, monthName, monthRange } from "../months";
import { tracksCards, walletLabel } from "../wallets";

function purchases(n: number): string {
  return `${n} ${n === 1 ? "purchase" : "purchases"}`;
}

/** "3 purchases", and any foreign amounts left out for want of a rate, as the rest of the page says it. */
function detail(spend: CardSpend): string {
  const left = spend.unconverted.map((m: Money) => formatMoney(m)).join(", ");
  return [purchases(spend.count), left && `${left} left out: no rate`].filter(Boolean).join(" · ");
}

/** The ledger for one card (or "none": no card noted) in one month. */
function ledgerFor(card: string, month: MonthKey): string {
  const { start, end } = monthRange(month);
  return `/accounting/ledger?paid_with=${encodeURIComponent(card)}&start=${start}&end=${end}`;
}

/** What each card paid for in the month on the Money overview, largest first, and a quieter line for
 * expenses with no card noted. Only for someone who tracks cards and has a card; one request for all of them. */
export function CardsSpend({ me, month, past }: { me: Me; month: MonthKey; past: boolean }) {
  const track = tracksCards(me);
  const wallets = useQuery({
    queryKey: ["wallets"],
    queryFn: () => api<Wallet[]>("/wallets"),
    enabled: track,
  }).data;
  const show = track && Boolean(wallets?.some((w) => w.kind === "card"));
  const spend = useQuery({
    queryKey: ["wallets", "spend", "all", month],
    queryFn: () => api<AllCardSpend>(`/wallets/spend?month=${month}`),
    enabled: show,
  });
  if (!show) return null;

  const named = new Map((wallets ?? []).map((w) => [w.id, w]));
  const cards = (spend.data?.wallets ?? []).filter((c) => named.has(c.wallet_id));
  const none = spend.data?.no_card;
  const noneShown = none !== undefined && (none.count > 0 || none.unconverted.length > 0);
  return (
    <Block id="cards" title="Cards">
      {spend.isError ? (
        <LoadError message="Couldn't load what your cards paid for." query={spend} />
      ) : !spend.data ? (
        <p className="state">Loading…</p>
      ) : cards.length === 0 && !noneShown ? (
        <p className="state">{past ? `Nothing on your cards in ${monthName(month)}` : "Nothing on your cards this month"}</p>
      ) : (
        <RowList aria-label="What each card paid for">
          {cards.map((c) => (
            <Row
              key={c.wallet_id}
              title={walletLabel(named.get(c.wallet_id)!)}
              sub={detail(c)}
              trailing={formatMoney(c.total)}
              to={ledgerFor(c.wallet_id, month)}
            />
          ))}
          {noneShown && none && (
            <Row
              key="none"
              title={<span className="muted">No card noted</span>}
              sub={detail(none)}
              trailing={<span className="muted">{formatMoney(none.total)}</span>}
              to={ledgerFor("none", month)}
            />
          )}
        </RowList>
      )}
    </Block>
  );
}
