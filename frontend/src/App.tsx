import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter } from "react-router";
import { ApiError } from "./api/client";
import { AuthGate } from "./auth/AuthGate";
import { AppStatus } from "./shells/AppStatus";
import { PushSync } from "./shells/PushEntry";
import { Shell } from "./shells/Shell";

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Authentication errors are handled by the gate, not retried.
        retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
        staleTime: 30_000,
      },
    },
  });
}

export function App({ queryClient }: { queryClient?: QueryClient }) {
  const [client] = useState(() => {
    // React Query assumes it starts online and hears only later changes, so after an offline
    // reload (the service worker's shell, D-130) its first fetches would fail and never be
    // retried. Starting from the browser's view pauses them until the network returns.
    onlineManager.setOnline(navigator.onLine);
    return queryClient ?? makeQueryClient();
  });
  return (
    <QueryClientProvider client={client}>
      <BrowserRouter basename="/app">
        <AuthGate>
          <Shell />
          <PushSync />
        </AuthGate>
      </BrowserRouter>
      <AppStatus />
    </QueryClientProvider>
  );
}
