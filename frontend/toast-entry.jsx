// react-hot-toast for the plain-JS Dispatch page.
// Bundled with React into static/toast.js (npm run build). Mounts one <Toaster/> and exposes window.dtoast.
import { createRoot } from "react-dom/client";
import toast, { Toaster, ToastBar } from "react-hot-toast";

// Matches the editorial theme; CSS variables make it follow light/dark mode automatically.
const css = `
.dt-msg { display:flex; flex-direction:column; gap:3px; margin:0 2px 0 4px; min-width:0; }
.dt-title { font:700 0.98rem/1.3 Georgia, "Iowan Old Style", "Times New Roman", serif; color:var(--ink); }
.dt-body { font-size:0.85rem; line-height:1.4; color:var(--mute); }
.dt-act { align-self:flex-start; margin-top:6px; font:700 0.68rem ui-monospace, "Cascadia Mono", Consolas, monospace; letter-spacing:.1em;
          text-transform:uppercase; background:var(--ink); color:var(--bg); border:0; border-radius:2px; padding:7px 11px; cursor:pointer; }
.dt-act:hover { background:var(--a1); color:var(--on); }
.dt-row { display:flex; gap:8px; flex-wrap:wrap; }
.dt-ghost { background:transparent; color:var(--ink); border:1px solid var(--ink); }
.dt-ghost:hover { background:var(--surface2); color:var(--ink); }
.dt-danger { background:#c8102e; color:#fff; }
.dt-x { flex:none; align-self:flex-start; background:none; border:0; color:var(--mute); cursor:pointer; font-size:0.9rem; padding:2px 4px; margin-left:4px; }
.dt-x:hover { color:var(--ink); }
`;

const base = {
  background: "var(--surface)", color: "var(--ink)", border: "1px solid var(--ink)", borderRadius: "2px",
  boxShadow: "5px 5px 0 var(--a2), 0 12px 30px rgba(0,0,0,.18)", padding: "12px 12px 12px 14px", maxWidth: "430px",
  fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif', fontSize: "0.92rem",
};

function Msg({ t, title, body, action, onAction }) {
  return (
    <div className="dt-msg">
      <div className="dt-title">{title}</div>
      {body ? <div className="dt-body">{body}</div> : null}
      {action ? (
        <button className="dt-act" onClick={() => { toast.dismiss(t.id); onAction && onAction(); }}>{action}</button>
      ) : null}
    </div>
  );
}

function App() {
  return (
    <Toaster
      position="top-right"
      gutter={12}
      containerStyle={{ top: 70, right: 18, zIndex: 100000 }}
      toastOptions={{
        duration: 5000,
        style: base,
        success: { iconTheme: { primary: "#1c8a4b", secondary: "#ffffff" } },
        error: { duration: 7000, iconTheme: { primary: "#c8102e", secondary: "#ffffff" } },
        // a loading toast stays until it is turned into a success/error (the 5 s default must not apply to it)
        loading: { duration: Infinity, iconTheme: { primary: "#c8102e", secondary: "rgba(128,128,128,.3)" } },
      }}
    >
      {(t) => (
        <ToastBar toast={t}>
          {({ icon, message }) => (
            <>
              {icon}
              {message}
              {t.type !== "loading" && (
                <button className="dt-x" aria-label="Dismiss" onClick={() => (pending.has(t.id) ? settle(t.id, false) : toast.dismiss(t.id))}>✕</button>
              )}
            </>
          )}
        </ToastBar>
      )}
    </Toaster>
  );
}

// kind: "success" | "error" | "loading" | "info" | "warn"
function show(kind, title, opts = {}) {
  const { body, action, onAction, id, duration, icon } = opts;
  const content = (t) => <Msg t={t} title={title} body={body} action={action} onAction={onAction} />;
  const options = { id };
  if (duration !== undefined) options.duration = duration;      // only override when asked, so per-type defaults apply
  else if (action) options.duration = 9000;
  if (icon) options.icon = icon;
  if (kind === "success") return toast.success(content, options);
  if (kind === "error") return toast.error(content, options);
  if (kind === "loading") return toast.loading(content, options);
  return toast(content, { ...options, icon: icon || (kind === "warn" ? "⏰" : "📝") });
}

// A confirmation as a toast (replaces the browser's confirm(), which can be blocked or dismissed).
const pending = new Map();          // toast id -> resolve(boolean)
function settle(id, value) {
  const resolve = pending.get(id);
  if (resolve) { pending.delete(id); resolve(value); }
  toast.dismiss(id);
}
function ConfirmMsg({ t, title, body, ok, cancel, danger }) {
  return (
    <div className="dt-msg">
      <div className="dt-title">{title}</div>
      {body ? <div className="dt-body">{body}</div> : null}
      <div className="dt-row">
        <button className={"dt-act" + (danger ? " dt-danger" : "")} autoFocus onClick={() => settle(t.id, true)}>{ok}</button>
        <button className="dt-act dt-ghost" onClick={() => settle(t.id, false)}>{cancel}</button>
      </div>
    </div>
  );
}
function confirmToast(title, o = {}) {
  return new Promise((resolve) => {
    const id = toast(
      (t) => <ConfirmMsg t={t} title={title} body={o.body} ok={o.confirmLabel || "Confirm"} cancel={o.cancelLabel || "Cancel"} danger={o.danger} />,
      { duration: Infinity, position: "top-center", icon: o.icon || "📝", id: o.id }
    );
    pending.set(id, resolve);
  });
}

window.dtoast = {
  success: (title, o) => show("success", title, o),
  error: (title, o) => show("error", title, o),
  loading: (title, o) => show("loading", title, o),
  info: (title, o) => show("info", title, o),
  warn: (title, o) => show("warn", title, o),
  confirm: confirmToast,
  dismiss: (id) => (pending.has(id) ? settle(id, false) : toast.dismiss(id)),
};

const style = document.createElement("style");
style.textContent = css;
document.head.appendChild(style);
const host = document.createElement("div");
host.id = "toast-root";
document.body.appendChild(host);
createRoot(host).render(<App />);
