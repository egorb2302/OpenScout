import { BrowserRouter, Link, Route, Routes } from "react-router";
import { AppProvider } from "./shell/AppContext";
import { AppFrame } from "./shell/Sidebar";
import { EmptyState } from "./components/States";
import { SpacesPage } from "./pages/SpacesPage";
import { MaterialsPage } from "./pages/MaterialsPage";
import { ResearchPage } from "./pages/ResearchPage";
import { ComparePage } from "./pages/ComparePage";
import { RunsPage } from "./pages/RunsPage";
import { DemoPage } from "./pages/DemoPage";

function NotFoundPage() {
  return (
    <AppFrame centerTitle="Not found" breadcrumb={<span className="crumb-current">Not found</span>}>
      <div className="page-shell">
        <EmptyState
          icon="search"
          title="This page does not exist"
          message="The address is not part of the workspace shell"
          action={
            <Link className="btn btn-primary" to="/">
              Back to spaces
            </Link>
          }
        />
      </div>
    </AppFrame>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppProvider>
        <Routes>
          <Route path="/" element={<SpacesPage />} />
          <Route path="/demo" element={<DemoPage />} />
          <Route path="/spaces/:spaceId/materials" element={<MaterialsPage />} />
          <Route path="/spaces/:spaceId/research" element={<ResearchPage />} />
          <Route path="/spaces/:spaceId/compare" element={<ComparePage />} />
          <Route path="/spaces/:spaceId/runs" element={<RunsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </AppProvider>
    </BrowserRouter>
  );
}
