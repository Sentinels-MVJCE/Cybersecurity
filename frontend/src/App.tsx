import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { AdminDashboardPage } from "./pages/AdminDashboardPage";
import { AdminManagePage } from "./pages/AdminManagePage";
import { AdminCbtMonitorPage } from "./pages/AdminCbtMonitorPage";
import { AssignmentDetailPage } from "./pages/AssignmentDetailPage";
import { AssignmentsListPage } from "./pages/AssignmentsListPage";
import { AssignmentWizardPage } from "./pages/AssignmentWizardPage";
import { AuditLogsPage } from "./pages/AuditLogsPage";
import { BatchPaperDetailsPage } from "./pages/BatchPaperDetailsPage";
import { CandidateExamPage } from "./pages/CandidateExamPage";
import { CandidateLoginPage } from "./pages/CandidateLoginPage";
import { CentreDetailPage } from "./pages/CentreDetailPage";
import { CentresListPage } from "./pages/CentresListPage";
import { CentresReleasePage } from "./pages/CentresReleasePage";
import { CompromisedQuestionDetailPage } from "./pages/CompromisedQuestionDetailPage";
import { CompromisedQuestionsPage } from "./pages/CompromisedQuestionsPage";
import { LoginPage } from "./pages/LoginPage";
import { LeakInvestigationDetailPage } from "./pages/LeakInvestigationDetailPage";
import { LeakInvestigationsPage } from "./pages/LeakInvestigationsPage";
import { PackageDetailPage } from "./pages/PackageDetailPage";
import { PackagesListPage } from "./pages/PackagesListPage";
import { PaperDetailsPage } from "./pages/PaperDetailsPage";
import { PaperGeneratorPage } from "./pages/PaperGeneratorPage";
import { QuestionBankPage } from "./pages/QuestionBankPage";
import { QuestionSubmissionPage } from "./pages/QuestionSubmissionPage";
import { RecoveryDetailPage } from "./pages/RecoveryDetailPage";
import { RecoveryManagementPage } from "./pages/RecoveryManagementPage";
import { SecureReleasePage } from "./pages/SecureReleasePage";
import { SetterDashboardPage } from "./pages/SetterDashboardPage";
import { ViolationsPage } from "./pages/ViolationsPage";

function RootRedirect() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="login-shell">
        <div className="panel">Loading session...</div>
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return <Navigate to={user.role === "ADMIN" ? "/admin" : "/setter"} replace />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/cbt/login" element={<CandidateLoginPage />} />
      <Route path="/cbt/exam" element={<CandidateExamPage />} />
      <Route path="/" element={<RootRedirect />} />

      <Route element={<ProtectedRoute allowedRole="SETTER" />}>
        <Route element={<AppShell />}>
          <Route path="/setter" element={<SetterDashboardPage />} />
          <Route path="/setter/submit" element={<QuestionSubmissionPage />} />
          <Route path="/setter/edit" element={<QuestionSubmissionPage />} />
        </Route>
      </Route>

      <Route element={<ProtectedRoute allowedRole="ADMIN" />}>
        <Route element={<AppShell />}>
          <Route path="/admin" element={<AdminDashboardPage />} />
          <Route path="/admin/questions" element={<QuestionBankPage />} />
          <Route path="/admin/manage" element={<AdminManagePage />} />
          <Route path="/admin/papers" element={<PaperGeneratorPage />} />
          <Route path="/admin/papers/:paperId" element={<PaperDetailsPage />} />
          <Route
            path="/admin/batch-papers/:paperPublicId"
            element={<BatchPaperDetailsPage />}
          />
          <Route path="/admin/centres" element={<CentresListPage />} />
          <Route path="/admin/centres/:centrePublicId" element={<CentreDetailPage />} />
          <Route path="/admin/assignments" element={<AssignmentsListPage />} />
          <Route path="/admin/assignments/new" element={<AssignmentWizardPage />} />
          <Route
            path="/admin/assignments/:assignmentPublicId"
            element={<AssignmentDetailPage />}
          />
          <Route path="/admin/packages" element={<PackagesListPage />} />
          <Route path="/admin/packages/:packagePublicId" element={<PackageDetailPage />} />
          <Route path="/admin/secure-release" element={<SecureReleasePage />} />
          <Route path="/admin/cbt-monitor" element={<AdminCbtMonitorPage />} />
          <Route path="/admin/investigations" element={<LeakInvestigationsPage />} />
          <Route path="/admin/violations" element={<ViolationsPage />} />
          <Route
            path="/admin/investigations/:casePublicId"
            element={<LeakInvestigationDetailPage />}
          />
          <Route path="/admin/compromised-questions" element={<CompromisedQuestionsPage />} />
          <Route
            path="/admin/compromised-questions/:questionPublicId"
            element={<CompromisedQuestionDetailPage />}
          />
          <Route path="/admin/recovery-cases" element={<RecoveryManagementPage />} />
          <Route
            path="/admin/recovery-cases/:casePublicId"
            element={<RecoveryDetailPage />}
          />
          <Route path="/admin/release" element={<CentresReleasePage />} />
          <Route path="/admin/audit" element={<AuditLogsPage />} />
        </Route>
      </Route>

      <Route path="*" element={<RootRedirect />} />
    </Routes>
  );
}

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
