import "@fontsource-variable/bricolage-grotesque/opsz.css";
import "@fontsource-variable/newsreader/opsz.css";
import "@fontsource-variable/newsreader/opsz-italic.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "../../styles.css";
import { Lab } from "./Lab";
import "./lab.css";

const root = document.getElementById("root");
if (!root) throw new Error("#root missing");
createRoot(root).render(
  <StrictMode>
    <Lab search={window.location.search} />
  </StrictMode>,
);
