import { Component, type ReactNode, useEffect, useState } from "react";

import { type FrameBlock, SpaceFrame, bandFor } from "../SpaceFrame";
import { LOOKS, type BlockAction, type Look } from "../types";
import { LAYOUT_COUNT, LAYOUT_SEED, makeLayout } from "./layouts";
import { LAB_BLOCKS, type Example, type LabBlock } from "./registry";
import { STEPS, stepFor } from "./steps";

/**
 * The block lab (ADR 0009, plan step 1.3): every example of every block, drawn on the real space frame in each
 * look and band, and addressable by URL so a person can look and a test can measure.
 *
 *   /lab.html                                   an index
 *   /lab.html?block=list                        every example of one block, in both looks, hero and ordinary bands
 *   /lab.html?block=list&example=longest&look=party&band=hero&width=320
 *   /lab.html?layout=7                          one of the random layouts (seeded; `seed=` changes it)
 *
 *   /lab.html?block=fill&step=reached&look=track  one block drawn before a change; "Play the change" (or
 *                                               `window.labStep()`) hands it the after state, as the page does
 *
 * `band` is `hero` (band 1, under the title), `ordinary` (bands 2, 3 and 4) or `all`. `width` only narrows the page
 * for a person with a wide screen; the tests set the screen's width instead. Every drawn block sits in an element
 * with `data-lab-example`, `data-block`, `data-example`, `data-look` and `data-band`: that is what the checks read.
 */

export type LabQuery = {
  block: string | null;
  example: string | null;
  look: Look | null;
  band: "hero" | "ordinary" | "all";
  width: number | null;
  layout: number | null;
  seed: number;
  /** A change to play (steps.ts): the step's name, or "" for the block's first one; null for none. */
  step: string | null;
};

export function parseQuery(search: string): LabQuery {
  const q = new URLSearchParams(search);
  const look = q.get("look");
  const band = q.get("band");
  const num = (key: string) => {
    const v = q.get(key);
    return v !== null && /^\d+$/.test(v) ? Number(v) : null;
  };
  return {
    block: q.get("block"),
    example: q.get("example"),
    look: (LOOKS as readonly string[]).includes(look ?? "") ? (look as Look) : null,
    band: band === "hero" || band === "ordinary" ? band : "all",
    width: num("width"),
    layout: num("layout"),
    seed: num("seed") ?? LAYOUT_SEED,
    step: q.has("step") ? (q.get("step") ?? "") : null,
  };
}

type Act = (action: BlockAction) => void;

/** Keeps one block that throws from taking its labelled box with it, so the checks can name it. */
class Catch extends Component<{ children: ReactNode }, { message: string | null }> {
  state: { message: string | null } = { message: null };
  static getDerivedStateFromError(error: unknown) {
    return { message: error instanceof Error ? error.message : String(error) };
  }
  componentDidCatch(error: unknown) {
    console.error("lab: a block threw", error);
  }
  render() {
    return this.state.message === null ? this.props.children : <p data-lab-error="">The block threw: {this.state.message}</p>;
  }
}

function LabExample(props: { block: LabBlock; example: Example; look: Look; band: number; label?: string; act: Act }) {
  const { block, example, look, band, label, act } = props;
  const { Component } = block;
  return (
    <div
      data-lab-example=""
      data-block={block.name}
      data-example={label ?? example.name}
      data-look={look}
      data-band={band}
    >
      {block.problem || !Component ? (
        <p data-lab-error="">{block.problem ?? "no component"}</p>
      ) : (
        <Catch>
          <Component look={look} heading={example.heading} data={example.data} onAction={act} />
        </Catch>
      )}
    </div>
  );
}

function frameBlock(p: { block: LabBlock; example: Example; look: Look; index: number; label?: string; act: Act }): FrameBlock {
  const { block, example, look, index, label, act } = p;
  return {
    id: `${block.name}-${example.name}-${index}`,
    heading: example.heading,
    content: <LabExample block={block} example={example} look={look} band={bandFor(index)} label={label} act={act} />,
  };
}

const FILLER: FrameBlock = {
  id: "hero-filler",
  heading: "",
  content: <p className="lab-filler">Band 1 is the hero: it holds the title and the first block.</p>,
};

function BlockFrames({ block, query, act }: { block: LabBlock; query: LabQuery; act: Act }) {
  const looks = query.look ? [query.look] : LOOKS;
  const examples = block.examples.filter((e) => query.example === null || e.name === query.example);
  const frames: ReactNode[] = [];
  for (const look of looks) {
    for (const example of examples) {
      if (query.band !== "ordinary") {
        frames.push(
          <SpaceFrame
            key={`${look}-${example.name}-hero`}
            look={look}
            title={`${block.name}: ${example.name}`}
            goal={`${look} look, hero band`}
            blocks={[frameBlock({ block, example, look, index: 0, act })]}
          />,
        );
      }
      if (query.band !== "hero") {
        frames.push(
          <SpaceFrame
            key={`${look}-${example.name}-ordinary`}
            look={look}
            title={`${block.name}: ${example.name}`}
            goal={`${look} look, bands 2 to 4`}
            blocks={[FILLER, ...[1, 2, 3].map((index) => frameBlock({ block, example, look, index, act }))]}
          />,
        );
      }
    }
  }
  if (block.problem && frames.length === 0) frames.push(<p key="problem" data-lab-error="">{block.name}: {block.problem}</p>);
  return <>{frames}</>;
}

function LayoutFrame({ query, act }: { query: LabQuery; act: Act }) {
  const drawable = LAB_BLOCKS.filter((b) => b.Component && b.examples.length > 0);
  const layout = makeLayout(query.seed, query.layout ?? 0, drawable);
  const blocks = layout.blocks.flatMap((entry, index) => {
    const block = drawable.find((b) => b.name === entry.block);
    const example = block?.examples.find((e) => e.name === entry.example);
    return block && example
      ? [frameBlock({ block, example, look: layout.look, index, label: `layout ${layout.index}: ${example.name}`, act })]
      : [];
  });
  return (
    <SpaceFrame
      look={layout.look}
      title={`Layout ${layout.index}`}
      goal={`${layout.look} look, ${layout.blocks.length} blocks, seed ${layout.seed}`}
      blocks={blocks}
    />
  );
}

function Index() {
  return (
    <div className="lab-index">
      <h2>Blocks</h2>
      <ul>
        {LAB_BLOCKS.map((b) => (
          <li key={b.name}>
            <a href={`?block=${b.name}`}>{b.name}</a>: {b.examples.map((e) => e.name).join(", ") || "no examples"}
            {b.problem && <strong className="lab-problem"> ({b.problem})</strong>}
          </li>
        ))}
      </ul>
      <h2>Changes to play</h2>
      <ul>
        {Object.entries(STEPS).flatMap(([name, steps]) =>
          steps.map((st) => (
            <li key={`${name}-${st.name}`}>
              <a href={`?block=${name}&step=${st.name}`}>
                {name}: {st.name}
              </a>
              {": "}
              {st.what}
            </li>
          )),
        )}
      </ul>
      <h2>Random layouts</h2>
      <p>
        {Array.from({ length: LAYOUT_COUNT }, (_, i) => (
          <a key={i} href={`?layout=${i}`} className="lab-chip">
            {i}
          </a>
        ))}
      </p>
    </div>
  );
}

/** One block, drawn before a change and then after it, in each look (or the one asked for). */
function StepFrames({ block, query, phase, act }: { block: LabBlock; query: LabQuery; phase: "before" | "after"; act: Act }) {
  const step = stepFor(block.name, query.step);
  if (!step || !block.Component) return <p data-lab-error="">{block.name} has no change to play (lab/steps.ts)</p>;
  const looks = query.look ? [query.look] : LOOKS;
  const example: Example = { name: step.name, heading: block.examples[0]?.heading ?? "", data: phase === "after" ? step.after : step.before };
  const bandIndex = query.band === "ordinary" ? 1 : 0;
  return (
    <>
      {looks.map((look) => (
        <SpaceFrame
          key={look}
          look={look}
          title={`${block.name}: ${step.name}`}
          goal={step.what}
          blocks={[frameBlock({ block, example, look, index: bandIndex, label: step.name, act })]}
        />
      ))}
    </>
  );
}

export function Lab({ search }: { search: string }) {
  const query = parseQuery(search);
  const [last, setLast] = useState<BlockAction | null>(null);
  const [phase, setPhase] = useState<"before" | "after">("before");
  const act: Act = (action) => setLast(action);
  useEffect(() => {
    void document.fonts.ready.then(() => {
      document.documentElement.dataset.labReady = "1";
    });
  }, []);
  // The change can be played from the button, from a test (`window.labStep()`), or by asking for `&phase=after`.
  useEffect(() => {
    if (query.step === null) return;
    (window as unknown as { labStep?: () => void }).labStep = () => setPhase("after");
    return () => void delete (window as unknown as { labStep?: () => void }).labStep;
  }, [query.step]);

  const block = query.block ? LAB_BLOCKS.find((b) => b.name === query.block) : null;
  let page: ReactNode;
  if (query.layout !== null) page = <LayoutFrame query={query} act={act} />;
  else if (query.block !== null && query.step !== null) {
    page = block ? <StepFrames block={block} query={query} phase={phase} act={act} /> : <p data-lab-error="">No block called {query.block}.</p>;
  } else if (query.block !== null) {
    page = block ? <BlockFrames block={block} query={query} act={act} /> : <p data-lab-error="">No block called {query.block}.</p>;
  } else page = <Index />;

  return (
    <>
      <header className="lab-bar">
        <a href="?">Block lab</a>
        {query.step !== null && (
          <span className="lab-step">
            <button type="button" data-lab-step="" disabled={phase === "after"} onClick={() => setPhase("after")}>
              Play the change
            </button>
            <button type="button" data-lab-reset="" disabled={phase === "before"} onClick={() => setPhase("before")}>
              Back
            </button>
          </span>
        )}
        <output data-lab-action="">{last ? `Last action: ${JSON.stringify(last)}` : "No action yet"}</output>
      </header>
      <main className="lab-stage" style={query.width ? { maxWidth: `${query.width}px` } : undefined}>
        {page}
      </main>
    </>
  );
}
