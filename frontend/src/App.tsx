import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { AuthProvider, useAuth } from "./lib/auth";
import { LiveProvider } from "./lib/live";
import Login from "./pages/Login";
import Overview from "./pages/Overview";

const MachineDetail = lazy(() => import("./pages/MachineDetail"));
const Alerts = lazy(() => import("./pages/Alerts"));
const Assistant = lazy(() => import("./pages/Assistant"));
const Maintenance = lazy(() => import("./pages/Maintenance"));
const Security = lazy(() => import("./pages/Security"));
const Devices = lazy(() => import("./pages/Devices"));
const Models = lazy(() => import("./pages/Models"));
const Lab = lazy(() => import("./pages/Lab"));

function Shell() {
  const { user, loading } = useAuth();
  if (loading) return <Spinner label="Starting…" />;
  if (!user) return <Login />;
  return (
    <LiveProvider enabled={!!user}>
      <Suspense fallback={<Spinner />}>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Overview />} />
            <Route path="machines/:id" element={<MachineDetail />} />
            <Route path="alerts" element={<Alerts />} />
            <Route path="assistant" element={<Assistant />} />
            <Route path="maintenance" element={<Maintenance />} />
            <Route path="security" element={<Security />} />
            <Route path="devices" element={<Devices />} />
            <Route path="models" element={<Models />} />
            <Route path="lab" element={<Lab />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </Suspense>
    </LiveProvider>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Shell />
      </AuthProvider>
    </BrowserRouter>
  );
}
