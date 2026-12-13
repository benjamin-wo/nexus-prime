import { type Edit, type Figures, setFigure, setGrams } from "./estimateEdit";

const FIELDS: { key: keyof Omit<Figures, "grams">; label: string }[] = [
  { key: "kcal", label: "kcal" },
  { key: "protein_g", label: "Protein (g)" },
  { key: "carbs_g", label: "Carbs (g)" },
  { key: "fat_g", label: "Fat (g)" },
];

/**
 * The figures of an estimated item, editable: kcal, protein, carbs and fat for the grams shown. Changing the grams rescales
 * the figures from what the item is made of per 100 g; typing a figure changes what it is made of. Saving keeps the item as
 * the person's own dish for next time.
 */
export function EstimateFields({ name, edit, onChange }: { name: string; edit: Edit; onChange: (e: Edit) => void }) {
  return (
    <div className="health-stack" role="group" aria-label={`Figures for ${name}`}>
      <label className="field">
        Grams
        <input className="input" type="number" inputMode="decimal" min="1" step="any" value={edit.figures.grams} onChange={(e) => onChange(setGrams(edit, e.target.value))} />
      </label>
      {FIELDS.map((f) => (
        <label key={f.key} className="field">
          {f.label}
          <input className="input" type="number" inputMode="decimal" min="0" step="any" value={edit.figures[f.key]} onChange={(e) => onChange(setFigure(edit, f.key, e.target.value))} />
        </label>
      ))}
    </div>
  );
}
