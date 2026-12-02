import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { get, type System } from "../api/client";
import { KONAMI, konamiStep } from "./eggs";

interface Eggs {
  enabled: boolean;
  captain: boolean;
}

const EggsCtx = createContext<Eggs>({ enabled: false, captain: false });

export function EggsProvider({ children }: { children: ReactNode }) {
  const { data } = useQuery({ queryKey: ["system"], queryFn: () => get<System>("/system") });
  const enabled = data?.easter_eggs === true;
  const [captain, setCaptain] = useState(() => sessionStorage.getItem("captain") === "1");

  useEffect(() => {
    if (!enabled) return;
    let index = 0;
    const onKey = (e: KeyboardEvent) => {
      index = konamiStep(index, e.key);
      if (index === KONAMI.length) {
        sessionStorage.setItem("captain", "1");
        setCaptain(true);
        index = 0;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);

  return <EggsCtx.Provider value={{ enabled, captain: enabled && captain }}>{children}</EggsCtx.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export const useEggs = () => useContext(EggsCtx);
