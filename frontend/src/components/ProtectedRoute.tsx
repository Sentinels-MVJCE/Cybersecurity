import { Navigate, Outlet } from "react-router-dom";
import type { UserRole } from "../api/types";
import { useAuth } from "../context/AuthContext";

interface ProtectedRouteProps {
  allowedRole?: UserRole;
}

export function ProtectedRoute({ allowedRole }: ProtectedRouteProps) {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="login-shell">
        <div className="panel">Verifying authenticated session...</div>
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (allowedRole && user.role !== allowedRole) {
    const home = user.role === "ADMIN" ? "/admin" : "/setter";
    return <Navigate to={home} replace />;
  }

  return <Outlet />;
}
