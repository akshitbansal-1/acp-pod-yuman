import { createBrowserRouter, type RouteObject } from "react-router";
import { Layout } from "./components/Layout";
import { Overview } from "./pages/Overview";
import { Changes } from "./pages/Changes";
import { RunPage } from "./pages/RunPage";
import { Incidents, IncidentPage } from "./pages/Incidents";
import { Services, ServicePage } from "./pages/Services";
import { SystemPage } from "./pages/SystemPage";
import { NotFound } from "./pages/NotFound";

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { path: "/", element: <Overview /> },
      { path: "/changes", element: <Changes /> },
      { path: "/runs/:id", element: <RunPage /> },
      { path: "/incidents", element: <Incidents /> },
      { path: "/incidents/:id", element: <IncidentPage /> },
      { path: "/services", element: <Services /> },
      { path: "/services/:name", element: <ServicePage /> },
      { path: "/system", element: <SystemPage /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export const router = () => createBrowserRouter(routes);
