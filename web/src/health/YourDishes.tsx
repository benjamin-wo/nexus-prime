import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { Toast } from "../components/Toast";
import { Button, Row, RowList } from "../components/ui";
import { bodyApi, bodyKey, type UserFood } from "./bodyApi";

/** "about 170 kcal per 100 g · usually 350 g"; just the usual serving, or nothing, in numbers-free mode. */
function dishLine(d: UserFood): string | undefined {
  if (d.kcal_per_100g == null) return undefined;
  const kcal = `${Math.round(Number(d.kcal_per_100g))} kcal per 100 g`;
  return d.usual_grams ? `${kcal} · usually ${Math.round(Number(d.usual_grams))} g` : kcal;
}

/**
 * Settings > Health data: the dishes whose figures the person corrected, which Nexus remembers per 100 g with their usual
 * serving and scales to each meal's portion. View and delete only (figures are edited on a meal); a delete has Undo.
 * Quiet when there are none or the list can't load.
 */
export function YourDishes() {
  const client = useQueryClient();
  const dishes = useQuery({ queryKey: bodyKey.userFoods, queryFn: bodyApi.userFoods });
  const [removed, setRemoved] = useState<UserFood | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeToast = useCallback(() => setRemoved(null), []);
  const list = dishes.data ?? [];
  if (list.length === 0 && !removed) return null;

  async function remove(d: UserFood) {
    setError(null);
    try {
      await bodyApi.deleteUserFood(d.id);
      setRemoved(d);
      await client.invalidateQueries({ queryKey: bodyKey.userFoods });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't remove that dish");
    }
  }

  async function undo() {
    const d = removed;
    setRemoved(null);
    if (!d) return;
    try {
      await bodyApi.restoreUserFood(d);
      await client.invalidateQueries({ queryKey: bodyKey.userFoods });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't put the dish back");
    }
  }

  return (
    <>
      {list.length > 0 && (
        <>
          <h3>Your dishes</h3>
          <p className="caption">Dishes you corrected. Nexus uses your numbers next time and scales them to the portion you have. Change them by editing a meal.</p>
          <RowList aria-label="Your dishes">
            {list.map((d) => (
              <Row
                key={d.id}
                title={d.name}
                sub={dishLine(d)}
                actions={
                  <Button size="sm" variant="text" aria-label={`Delete ${d.name}`} onClick={() => void remove(d)}>
                    Delete
                  </Button>
                }
              />
            ))}
          </RowList>
        </>
      )}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
      {removed && <Toast message={`Removed ${removed.name}.`} action={removed.kcal_per_100g != null ? { label: "Undo", run: () => void undo() } : undefined} onClose={closeToast} />}
    </>
  );
}
