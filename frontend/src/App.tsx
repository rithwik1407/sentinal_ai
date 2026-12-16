import { BrowserRouter, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Approvals from "./pages/Approvals";
import Evaluation from "./pages/Evaluation";
import IncidentDetail from "./pages/IncidentDetail";
import Incidents from "./pages/Incidents";
import LiveExecution from "./pages/LiveExecution";
import Overview from "./pages/Overview";
import SettingsPage from "./pages/Settings";
import Simulator from "./pages/Simulator";
import Tools from "./pages/Tools";

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Overview />} />
          <Route path="incidents" element={<Incidents />} />
          <Route path="incidents/:id" element={<IncidentDetail />} />
          <Route path="live" element={<LiveExecution />} />
          <Route path="live/:id" element={<LiveExecution />} />
          <Route path="approvals" element={<Approvals />} />
          <Route path="tools" element={<Tools />} />
          <Route path="simulator" element={<Simulator />} />
          <Route path="evaluation" element={<Evaluation />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<div className="text-muted">Page not found.</div>} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
