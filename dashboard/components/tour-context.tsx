"use client";

import { createContext, useContext } from "react";

export const storageKey = "gw_demo_tour";
export const initial = {
  index: 0, paused: false, team: false, keys: false,
  limit: 0, protected: false, detail: "",
};
export type State = typeof initial;
export const TourContext = createContext({
  step: "", advance: (): void => {}, state: initial,
  update: (() => {}) as (patch: Partial<State>) => void,
});
export const useTour = () => useContext(TourContext);
