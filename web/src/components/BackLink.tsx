import { createContext, type MouseEvent, type ReactNode, useContext } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { Icon } from "./Icon";

/** The page the person came from, when they followed a link inside the app to get here (the Shell sets it);
 * null after Back, a reload or a pasted address. */
export const PreviousPage = createContext<string | null>(null);

/** Going back the way the person came: `back` is true when there is an earlier page in the app, and `onClick`
 * (for a link to the parent page) then steps back in history instead of following the link. */
export function useBackTo() {
  const previous = useContext(PreviousPage);
  const { key, pathname } = useLocation();
  const navigate = useNavigate();
  const back = previous !== null && key !== "default" && previous !== pathname;
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!back || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(-1);
  };
  return { back, previous, onClick };
}

/** The way back from a page that sits inside another (Receipts by email, inside Settings). Where you came from
 * wins: with an earlier page in the app it goes back in history and, unless that page is `to`, just says "Back".
 * Otherwise it goes to `to`. Inside Telegram, where its own back button is showing, the shell hides it. */
export function BackLink({ to, children }: { to: string; children: ReactNode }) {
  const { back, previous, onClick } = useBackTo();
  return (
    <Link className="back-link" to={to} onClick={onClick}>
      <Icon name="chevronLeft" size={18} />
      {back && previous !== to ? "Back" : children}
    </Link>
  );
}
