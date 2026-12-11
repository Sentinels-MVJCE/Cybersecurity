import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

interface NavItem {
  to: string;
  label: string;
  end?: boolean;
}

const SETTER_NAV: NavItem[] = [
  { to: "/setter", label: "Setter Dashboard", end: true },
  { to: "/setter/submit", label: "Submit Question" },
];

const ADMIN_NAV: NavItem[] = [
  { to: "/admin", label: "Admin Dashboard", end: true },
  { to: "/admin/questions", label: "Question Bank" },
  { to: "/admin/manage", label: "Setters & Topics" },
  { to: "/admin/papers", label: "Paper Generator" },
  { to: "/admin/centres", label: "Exam Centres" },
  { to: "/admin/assignments", label: "Exam Assignments" },
  { to: "/admin/packages", label: "Encrypted Packages" },
  { to: "/admin/secure-release", label: "Secure Release" },
  { to: "/admin/cbt-monitor", label: "CBT Monitor & Sync" },
  { to: "/admin/investigations", label: "Leak Investigation" },
  { to: "/admin/violations", label: "Limit Violations" },
  { to: "/admin/compromised-questions", label: "Compromised Questions" },
  { to: "/admin/recovery-cases", label: "Recovery Workflow" },
  { to: "/admin/release", label: "Key Release" },
  { to: "/admin/audit", label: "Audit Logs" },
];

export function AppShell() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  if (!user) {
    return null;
  }

  const navItems = user.role === "ADMIN" ? ADMIN_NAV : SETTER_NAV;

  const handleLogout = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Primary Navigation">
        <div>
          <div className="brand">
            <h1 className="brand-title">SentinelExam</h1>
            <div className="brand-subtitle">
              {user.role === "ADMIN" ? "Admin / Trustee Core" : "Question Authoring"}
            </div>
          </div>
          <nav className="nav-list">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  isActive ? "nav-link active" : "nav-link"
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="sidebar-footer">
          <div className="user-pill">
            <div className="user-pill-name">{user.username}</div>
            <div className="user-pill-role">
              ROLE: {user.role === "ADMIN" ? "ADMIN / TRUSTEE" : "SETTER"}
            </div>
          </div>
          <button type="button" className="btn" onClick={() => void handleLogout()}>
            Sign Out
          </button>
        </div>
      </aside>

      <main className="main-content">
        <Outlet />
      </main>
    </div>
  );
}
