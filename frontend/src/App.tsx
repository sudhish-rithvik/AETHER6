import { lazy, Suspense, useEffect } from "react";
import { HashRouter, NavLink, Route, Routes } from "react-router";
import { Controls } from "./components/Controls";
import Overview from "./pages/Overview";
import { connect, useNetwork } from "./stores/network";

const LiveNetwork = lazy(() => import("./pages/LiveNetwork"));
const Healing = lazy(() => import("./pages/Healing"));
const Predictions = lazy(() => import("./pages/Predictions"));
const Twin = lazy(() => import("./pages/Twin"));
const Energy = lazy(() => import("./pages/Energy"));
const Scenarios = lazy(() => import("./pages/Scenarios"));
const Experiments = lazy(() => import("./pages/Experiments"));
const Logs = lazy(() => import("./pages/Logs"));

const PAGES = [
  ["/", "Overview", Overview],
  ["/network", "Live network", LiveNetwork],
  ["/healing", "Self-healing", Healing],
  ["/predictions", "Predictions", Predictions],
  ["/twin", "Digital twin", Twin],
  ["/energy", "Energy", Energy],
  ["/scenarios", "Scenarios", Scenarios],
  ["/experiments", "Experiments", Experiments],
  ["/logs", "Logs and runs", Logs],
] as const;

export function App() {
  useEffect(connect, []);
  const notice = useNetwork((s) => s.notice);
  const error = useNetwork((s) => s.simulation?.error);
  const problem = notice ?? error;
  return (
    <HashRouter>
      <div className="flex min-h-screen flex-col md:flex-row">
        <nav
          aria-label="Main"
          className="flex shrink-0 flex-wrap items-center gap-1 border-b border-line bg-surface p-3 md:w-48 md:flex-col md:items-stretch md:border-r md:border-b-0"
        >
          <div className="mr-3 px-2 md:mb-4">
            <div className="text-lg font-semibold">Aether6</div>
            <div className="text-xs text-muted">Predict. Adapt. Heal.</div>
          </div>
          {PAGES.map(([path, label]) => (
            <NavLink
              key={path}
              to={path}
              end
              className={({ isActive }) =>
                `rounded px-2 py-1.5 ${isActive ? "bg-raised font-medium" : "text-muted hover:text-ink"}`
              }
            >
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="min-w-0 flex-1">
          <Controls />
          {problem && (
            <div role="alert" className="flex items-start gap-3 border-b border-line bg-raised px-4 py-2">
              <span className="font-medium">Problem:</span>
              <span className="flex-1 whitespace-pre-line">{problem}</span>
              {notice && (
                <button
                  type="button"
                  className="underline"
                  onClick={() => useNetwork.getState().notify(null)}
                >
                  Dismiss
                </button>
              )}
            </div>
          )}
          <main className="p-4">
            <Suspense fallback={<p className="text-muted">Loading…</p>}>
              <Routes>
                {PAGES.map(([path, , Page]) => (
                  <Route key={path} path={path} element={<Page />} />
                ))}
              </Routes>
            </Suspense>
          </main>
        </div>
      </div>
    </HashRouter>
  );
}
