import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import "./app.css";
import { ExplorerPage } from "@/pages/explorer/ExplorerPage";
import { SessionsPage } from "@/pages/sessions/SessionsPage";
import { StackPage } from "@/pages/stack/StackPage";
import { StatsPage } from "@/pages/stats/StatsPage";
import { SystemPage } from "@/pages/system/SystemPage";

const queries = new QueryClient({
  defaultOptions: {
    // a page on a local dashboard: retried once, then the error is shown; the window regaining focus asks again
    queries: { retry: 1, refetchOnWindowFocus: true, staleTime: 2_000 },
  },
});

const router = createBrowserRouter([
  { path: "/", element: <ExplorerPage /> },
  { path: "/explorer", element: <ExplorerPage /> },
  { path: "/session", element: <SessionsPage /> },
  { path: "/stats", element: <StatsPage /> },
  { path: "/stack", element: <StackPage /> },
  { path: "/system", element: <SystemPage /> },
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queries}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
