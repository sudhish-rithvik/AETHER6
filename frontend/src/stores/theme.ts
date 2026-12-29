import { create } from "zustand";

type Theme = "dark" | "light";
const KEY = "aether6-theme";

function apply(theme: Theme): Theme {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem(KEY, theme);
  return theme;
}

export const useTheme = create<{ theme: Theme; toggle: () => void }>()((set, get) => ({
  theme: apply(localStorage.getItem(KEY) === "light" ? "light" : "dark"),
  toggle: () => set({ theme: apply(get().theme === "dark" ? "light" : "dark") }),
}));
