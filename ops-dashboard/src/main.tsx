import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "react-router";
import { ApiError } from "./api/client";
import { router } from "./routes";
import { EggsProvider } from "./eggs/EggsContext";
import "./global.css";

// Poll every 10 s; no websockets (docs/ARCHITECTURE-V2.md section 6).
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchInterval: 10_000,
      // A 4xx (for example an unknown run id) will not change on retry.
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 1,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <EggsProvider>
        <RouterProvider router={router()} />
      </EggsProvider>
    </QueryClientProvider>
  </StrictMode>,
);
