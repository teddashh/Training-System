import GuestTrainingPage from './GuestTraining';
import QuizRules from "./QuizRules";
import { leaveAttemptAddress, installRunPageLifecycle, clearAttemptRun, runEndedEvent } from "./attemptRun";
import { brand, signIn } from "./brand";
import { loadSession, type Session } from './bootstrap';
import { navigationAreas, activeArea, canOpenRoute } from "./navigation";
import AreaTabs from "./AreaTabs";
import LazyPageBoundary from "./LazyPageBoundary";
import { AccessContext, CurrentUserContext, roleLabel } from "./access";
import Brand from "./Brand";
import EnvironmentLabel, { EnvironmentLabelContext } from "./EnvironmentLabel";
import { t, useLocale, LanguagePicker, LanguageDownloadError, showLanguageError } from "./i18n";
import { lazy, useCallback, useEffect, useRef, useState } from "react";
import {
  ClipboardCheck,
  Layers3,
  BarChart3,
  Users,
  Settings as SettingsIcon,
  Search,
  HelpCircle,
  Menu,
  LogOut,
  ChevronRight,
  ArrowUpRight,
  RefreshCw,
  GraduationCap,
} from "lucide-react";
import { api } from "./api";
import { BrowserEntry } from "./SafeExamBrowser";
import { PhoneAnswer } from "./ExamFiles";
import { appPath, routePath } from "./paths";
import type { Course, Exam, User } from "./types";
import Login from "./Login";
import Registration from "./Registration";
import { parseRegistrationReturn, completeRegistration } from "./registration";

import { learnerCoursePage } from "./courseRouting";
import MyTraining from "./MyTraining";
import MyExams from "./MyExams";
import Attempt, { GuestExam } from "./Attempt";
import { Modal, ErrorBox, Spinner } from "./ui";
import PasswordDialog from './PasswordDialog';
import MyProfile from './MyProfile';
import { setDisplayTimeZone } from './datetime';

const LearningRecord = lazy(() => import('./LearningRecord'));
const Courses = lazy(() => import("./Courses"));
const Exams = lazy(() => import("./Exams"));
const Invitations = lazy(() => import("./Management").then(module => ({ default: module.Invitations })));
const People = lazy(() => import("./Management").then(module => ({ default: module.People })));
const Results = lazy(() => import("./Management").then(module => ({ default: module.Results })));
const Settings = lazy(() => import("./Management").then(module => ({ default: module.Settings })));
const Assignments = lazy(() => import("./Assignments"));
const QuestionBank = lazy(() => import("./QuestionBank"));
const NewTraining = lazy(() => import("./NewTraining"));
const TrainingPage = lazy(() => import("./TrainingPage"));
const ReportsOverview = lazy(() => import("./ReportsOverview"));
const Insights = lazy(() => import("./Insights"));
const Administration = lazy(() => import("./Administration"));
const Email = lazy(() => import("./Email"));

export default function App({ session }: { session: Session }) {
  const [environmentLabel, setEnvironmentLabel] = useState(session.environment_label ?? "");
  return <EnvironmentLabelContext.Provider value={environmentLabel}>
    <Application session={session} environmentLabel={environmentLabel} setEnvironmentLabel={setEnvironmentLabel} />
  </EnvironmentLabelContext.Provider>;
}

function Application({ session, environmentLabel, setEnvironmentLabel }: {
  session: Session;
  environmentLabel: string;
  setEnvironmentLabel: (label: string) => void;
}) {
  useLocale();
  const [user, updateUser] = useState<User | null>(session.user),
    [entra, setEntra] = useState(session.entra_enabled),
    [demo, setDemo] = useState(!!session.demo_mode),
    [path, setPath] = useState(routePath()),
    [courses, setCourses] = useState<Course[]>([]),
    [exams, setExams] = useState<Exam[]>([]),
    [error, setError] = useState(""),
    [refreshKey, setRefreshKey] = useState(0),
    [mobile, setMobile] = useState(false),
    [query, setQuery] = useState(""),
    [help, setHelp] = useState(false),
    [profile, setProfile] = useState(false),
    [account, setAccount] = useState(false),
    [record, setRecord] = useState(false),
    [switching, setSwitching] = useState(false),
    [password, setPassword] = useState(false),
    [loading, setLoading] = useState(false);
  const [idleNotice, setIdleNotice] = useState(false);
  const [coursesReady, setCoursesReady] = useState(false);
  const [registrationResult, setRegistrationResult] = useState<{course: string; message: string} | null>(null);
  const [registrationBusy, setRegistrationBusy] = useState(false);
  const setUser = useCallback((next: User | null) => {
    setDisplayTimeZone(next?.time_zone);
    if (!next) {setAccount(false);setRecord(false);}
    updateUser(next);
  }, []);
  const currentUrl = useRef(window.location.href);
  const profileButton = useRef<HTMLButtonElement>(null);
  const go = useCallback((next: string, replace = false) => {
    leaveAttemptAddress(next);
    if (replace) history.replaceState({}, "", appPath(next));
    else history.pushState({}, "", appPath(next));
    currentUrl.current = window.location.href;
    setPath(new URL(next, window.location.origin).pathname);
    setMobile(false);
    setQuery("");
    window.scrollTo(0, 0);
  }, []);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    try {
      if (!user) {
        const kind = path === "/courses" ? "course" : path === "/exams" ? "exam" : null;
        const id = kind ? params.get(kind) : null;
        if (kind && id && /^[1-9]\d*$/.test(id)) {
          sessionStorage.setItem("training-registration", JSON.stringify({
            kind, id, register: kind === "course" && params.get("action") === "register", time: Date.now(),
          }));
        }
      } else {
        // Email verification on the public page completes locally.
        if (path.startsWith("/seb/") || path === "/upload-answer" || path === "/register" || path === "/join" || path === "/invite") return;
        const raw = sessionStorage.getItem("training-registration");
        sessionStorage.removeItem("training-registration");
        const target = parseRegistrationReturn(raw);
        if (target?.choice) {
          setRegistrationBusy(true);
          void completeRegistration(Number(target.id), target.session).then(message => {
            setRegistrationResult({course: target.id, message});
            go(`/courses?course=${target.id}&action=register`);
          }).catch(error => {
            setRegistrationResult({course: target.id, message: error.message});
            go(`/courses?course=${target.id}&action=register`);
          }).finally(() => {
            // The picker must use availability fetched after the admission attempt.
            setCourses([]); setExams([]); setLoading(true);
            setRefreshKey(value => value + 1); setRegistrationBusy(false);
          });
        } else if (target?.kind === "course") {
          go(`/courses?course=${target.id}${target.register ? "&action=register" : ""}`);
        } else if (target?.kind === "exam") {
          go(`/exams?exam=${target.id}`);
        } else if (path === "/") go("/my-training", true);
      }
    } catch { if (user && path === "/") go("/my-training", true); }
  }, [user,path,go]);
  const refresh = useCallback(() => setRefreshKey((v) => v + 1), []);
  useEffect(() => {
    const releaseLifecycle = installRunPageLifecycle(window);
    const pop = () => {
      const target = routePath() + window.location.search + window.location.hash;
      if (!window.dispatchEvent(new CustomEvent("training-before-pop", {cancelable: true, detail: target}))) { history.pushState({}, "", currentUrl.current); return; }
      leaveAttemptAddress(target);
      currentUrl.current = window.location.href; setPath(routePath());
    };
    window.addEventListener("popstate", pop);
    const refreshSession = () => loadSession()
      .then((s) => {
        setEnvironmentLabel(s.environment_label ?? "");
        setUser(s.user);
        setEntra(s.entra_enabled);
        setDemo(!!s.demo_mode);
      })
      .catch((e) => {
        if (e instanceof LanguageDownloadError) showLanguageError();
        else setError(e.message);
      });
    window.addEventListener('training-settings', refreshSession);
    return () => { releaseLifecycle(); window.removeEventListener("popstate", pop); window.removeEventListener('training-settings', refreshSession); };
  }, [setEnvironmentLabel]);
  useEffect(() => {
    if (!user || path === "/register" || path === "/join" || path === "/invite" || path.startsWith("/attempt/") || path.startsWith("/preview/"))
      return;
    let alive = true;
    setLoading(true);
    Promise.all([api<Course[]>("courses/"), api<Exam[]>("exams/")])
      .then(([c, e]) => {
        if (!alive) return;
        setCourses(c);
        setCoursesReady(true);
        setExams(e);
        setError("");
      })
      .catch((e) => {
        if (alive) setError(e.message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [user, refreshKey, path]);
  async function switchView() {
    if (!user?.can_switch_view || switching) return;
    setSwitching(true);
    setProfile(false);
    try {
      const data = await api<{user: User}>('auth/learner-view/', 'POST', {active: !user.learner_view});
      setUser(data.user);
      setCourses([]);
      setExams([]);
      setCoursesReady(false);
      setLoading(true);
      go('/my-training', true);
    } catch (e) {
      setError((e as Error).message);
    } finally { setSwitching(false); }
  }
  async function signOut(automatic = false) {
    try {
      await api("auth/logout/", "POST", {});
      setUser(null);
      setCourses([]);
      setExams([]);
      setCoursesReady(false);
      setProfile(false);
      go("/my-training", true);
    } catch (e) {
      if (automatic) throw e;
      setError((e as Error).message);
    }
  }
  async function idleSignOut(guest: boolean) {
    clearAttemptRun();
    window.dispatchEvent(new Event(runEndedEvent));
    if (guest) {
      await api("guest/end/", "POST", {});
      setUser(null); setCourses([]); setExams([]); setCoursesReady(false); setProfile(false);
      setIdleNotice(true);
      go("/invite", true);
    } else {
      await signOut(true);
      setIdleNotice(true);
    }
  }
  if (error && !user)
    return (
      <div className="connection-error">
        <ErrorBox
          message={t("Cannot connect to the learning platform: ") + error}
        />
        <button className="btn" onClick={() => window.location.reload()}>
          <RefreshCw size={16} />
          {t("Reconnect") + " "}
        </button>
      </div>
    );
  if (registrationBusy || (user && path === "/")) return <Spinner />;
  const browserEntry = /^\/seb\/([1-9]\d*)$/.exec(path);
  if (browserEntry) return <BrowserEntry id={browserEntry[1]} go={go} />;
  if (path === "/upload-answer") return <PhoneAnswer />;
  if (path === "/register") return <Registration user={user} entra={entra} onLogin={setUser} />;
  if (path === "/join") return <GuestTrainingPage go={go} onLeave={() => {
    setUser(null); setCourses([]); setExams([]); setCoursesReady(false); setProfile(false);
    setError(''); setIdleNotice(false); go('/', true);
  }}/>;
  if (path === "/invite") return <GuestExam go={go} idleNotice={idleNotice} onStarted={() => setIdleNotice(false)} />;
  if (path.startsWith("/attempt/"))
    return <Attempt key={path} id={path.split("/")[2]} go={go} onInactive={idleSignOut} guest={!user || new URLSearchParams(window.location.search).get("guest") === "1"} />;
  if (!user)
    return (
      <Login
        entra={entra}
        idleNotice={idleNotice}
        onLogin={(u) => {
          setIdleNotice(false);
          setUser(u);
          go(path === "/manage" && u.access.system_admin ? "/manage" : "/my-training", true);
        }}
      />
    );
  if (path.startsWith("/preview/"))
    return <Attempt key={path} id={path.split("/")[2]} go={go} preview />;
  const bareCourses = learnerCoursePage(user.access.courses, window.location.search);
  const nav = navigationAreas(user.access);
  // New training and training pages live under the Trainings tab and share its capability.
  const trainingRoute = /^\/authoring\/(new|[1-9]\d*)$/.test(path);
  const route = trainingRoute ? "/authoring" : path;
  const current = activeArea(user.access, route, window.location.search);
  const allowed = canOpenRoute(user.access, route);
  const icons = {learning: GraduationCap, training: Layers3, exams: ClipboardCheck, reports: BarChart3, people: Users, settings: SettingsIcon};
  const matches = [
    ...courses
      .filter((c) => c.title.toLowerCase().includes(query.toLowerCase()))
      .map((c) => ({
        id: "c" + c.id,
        title: c.title,
        type: t("Courses"),
        path: c.published ? `/courses?course=${c.id}` : `/authoring?course=${c.id}&action=edit`,
      })),
    ...exams
      .filter((e) => [e.title, ...e.course_links.map(c => c.title)].some(title => title.toLowerCase().includes(query.toLowerCase())))
      .map((e) => ({
        id: "e" + e.id,
        title: e.title,
        type: t("Assessment"),
        path: `/exams?exam=${e.id}${e.published ? "" : "&action=edit"}`,
      })),
  ].slice(0, 8);
  const topbarControls = (
    <>
      <button
        className="icon-btn mobile-toggle"
        aria-label={t("Open navigation")}
        onClick={() => setMobile(true)}
      >
        <Menu size={22} />
      </button>
      <div className="topbar-right">
        <LanguagePicker />
        <div className="global-search">
          <Search size={17} />
          <input
            placeholder={t("Search")}
            aria-label={t("Search everything")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <kbd>⌕</kbd>
          {query && (
            <div className="search-results">
              {matches.length ? (
                matches.map((m) => (
                  <button key={m.id} onClick={() => go(m.path)}>
                    <span>
                      <strong>{m.title}</strong>
                      <small>{m.type}</small>
                    </span>
                    <ChevronRight size={15} />
                  </button>
                ))
              ) : (
                <p>{t("No matching courses or exams")}</p>
              )}
            </div>
          )}
        </div>
        <span className="topbar-divider" />
        <div className="profile-wrap">
          <button
            className="profile-button"
            ref={profileButton}
            onClick={() => setProfile(!profile)}
            aria-expanded={profile}
          >
            <div className="avatar">{user.display_name.slice(0, 1)}</div>
            <div>
              <strong>{user.display_name}</strong>
              <span>
                {user.learner_view ? t('Learner view') : roleLabel(user.role)}
              </span>
            </div>
            <ChevronRight size={14} />
          </button>
          {profile && (
            <div className="profile-menu">
              <strong>{user.email || user.username}</strong>
              <span>{user.department || t("No department assigned")}</span>
              <button onClick={() => {
                profileButton.current?.focus();
                setProfile(false);
                setAccount(true);
              }}>{t('My profile')}</button>
              <button onClick={() => {
                profileButton.current?.focus();
                setProfile(false);
                setRecord(true);
              }}>{t('Training record')}</button>
              {user.can_switch_view && !user.learner_view && <button disabled={switching} onClick={switchView}>
                {t('Switch to learner view')}
              </button>}
              {signIn.password && (
                <button
                  onClick={() => {
                    profileButton.current?.focus();
                    setProfile(false);
                    setPassword(true);
                  }}
                >
                  {t("Change password")}
                </button>
              )}
              <button onClick={() => void signOut()}>
                <LogOut size={15} />
                {t("Sign out") + " "}
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
  return (
    <AccessContext.Provider value={user.access}><CurrentUserContext.Provider value={user}>
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        {t("Skip to main content") + " "}
      </a>
      {mobile && (
        <button
          className="sidebar-backdrop"
          aria-label={t("Close navigation")}
          onClick={() => setMobile(false)}
        />
      )}
      <aside className={"sidebar " + (mobile ? "open" : "")}>
        <a
          className="brand"
          href={appPath("/my-training")}
          onClick={(e) => {
            e.preventDefault();
            go("/my-training");
          }}
        >
          <Brand />
          <EnvironmentLabel />
          {brand.customized && <span className="organization-name">{brand.organization}</span>}
        </a>
        <nav aria-label={t("Main navigation")}>
          {nav.map(area => { const Icon = icons[area.id]; return <a key={area.id}
            href={appPath(area.tabs[0].path)} className={current?.id === area.id ? "active" : ""}
            aria-current={current?.id === area.id ? "page" : undefined}
            onClick={e => {e.preventDefault(); go(area.tabs[0].path);}}>
            <Icon size={19}/><span>{t(area.label)}</span>
          </a>; })}
        </nav>
        <div className="sidebar-bottom">
          <button className="sidebar-help" onClick={() => setHelp(true)}>
            <HelpCircle size={17} />
            {t("Help & support") + " "}
            <ArrowUpRight size={14} />
          </button>
          {demo && <div className="sidebar-version">{t("Demo environment · Synthetic data")}</div>}
        </div>
      </aside>
      <div className="main-wrap">
        <header className={"topbar" + (environmentLabel ? " topbar-environment" : "")}>
          {environmentLabel ? <div className="topbar-controls">{topbarControls}</div> : topbarControls}
          {!mobile && <EnvironmentLabel className="environment-label-topbar" />}
        </header>
        <main id="main-content" className={["/manage", "/people", "/settings", "/email"].includes(path) ? "management-surface" : undefined}>
          {user.learner_view && <div className="notice learner-view">
            <span>{t('Learner view')}</span>
            <button className="btn" disabled={switching} onClick={switchView}>{t('Return to staff view')}</button>
          </div>}
          {account && <MyProfile user={user} onClose={()=>setAccount(false)} onSaved={next=>{
            setUser(next);
            setAccount(false);
          }}/>}
          {current && <AreaTabs area={current} go={go}/>}
          {password && <PasswordDialog onClose={() => setPassword(false)} />}
          <LazyPageBoundary key={path}>
            {record && <LearningRecord user={user} onClose={()=>setRecord(false)}/>}
            <ErrorBox message={error} />
            {loading && !courses.length && !exams.length ? (
              <Spinner />
            ) : !allowed ? (
              <div className="panel not-found">
                <h1>{t("This page does not exist or is not accessible")}</h1>
                <button className="btn primary" onClick={() => go("/my-training")}>
                  {t("Back to My Training") + " "}
                </button>
              </div>
            ) : path === "/manage" ? (
              <Administration go={go} />
            ) : path === "/reports" ? (
              <ReportsOverview courses={courses} user={user} exams={exams} go={go} refreshKey={refreshKey}/>
            ) : path === "/my-training" ? (
              <MyTraining refreshKey={refreshKey} onSaved={refresh} go={go}/>
            ) : path === "/my-exams" ? (
              <MyExams exams={exams}/>
            ) : path === "/courses" ? (
              <>
              <Courses bare={bareCourses} loaded={coursesReady && !loading} registrationMessage={registrationResult?.course === new URLSearchParams(window.location.search).get('course') ? t(registrationResult.message) : undefined} key={"courses" + window.location.search} courses={courses} exams={exams} user={user} onSaved={refresh} go={go} />
              {bareCourses && <MyTraining refreshKey={refreshKey} onSaved={refresh} go={go}/>}
              </>
            ) : path === "/assignments" ? (
              <Assignments
                key={"assignments" + window.location.search}
                user={user}
                courses={courses}
                exams={exams}
                go={go}
                onSaved={refresh}
              />
            ) : path === "/question-bank" ? (
              <QuestionBank />
            ) : path === "/insights" ? (
              <Insights exams={exams} />
            ) : path === "/authoring" ? (
              <Courses key={"authoring" + window.location.search} courses={courses} exams={exams} user={user} onSaved={refresh} go={go} studio />
            ) : path === "/authoring/new" ? (
              <NewTraining go={go} />
            ) : trainingRoute ? (
              <TrainingPage key={path} id={Number(path.split("/")[2])} go={go} onSaved={refresh} />
            ) : path === "/exams" ? (
              <Exams demo={demo} key={"exams" + window.location.search}
                exams={exams}
                courses={courses}
                user={user}
                onSaved={refresh}
                go={go}
              />
            ) : path === "/invitations" ? (
              <Invitations key={window.location.search} exams={exams} />
            ) : path === "/results" ? (
              <Results
                user={user}
                exams={exams}
                refreshKey={refreshKey}
                onSaved={refresh}
                go={go}
              />
            ) : path === "/people" ? (
              <People currentUser={user} />
            ) : path === "/email" ? (
              <Email />
            ) : (
              <Settings user={user} exams={exams} go={go} />
            )}
            <footer className="app-footer">
              <span>
                © {new Date().getFullYear()} {brand.organization}

              </span>
            </footer>
          </LazyPageBoundary>
        </main>
      </div>
      {help && (
        <Modal
          title={t("Welcome to {organization}", { organization: brand.organization })}
          onClose={() => setHelp(false)}
        >
          <div className="modal-form help-content">
            <h3>{t("Start learning")}</h3>
            <p>
              {t(
                "Open a course to start or continue learning.",
              ) + " "}
            </p>
            <h3>{t("Take an assessment")}</h3>
            <h4>{t("Internal training exam")}</h4>
            <QuizRules style="internal" timed />
            <h4>{t("Standard exam")}</h4>
            <QuizRules style="standard" timed />
            {(user.access.courses !== "none" || user.access.invitations) && (
              <>
                <h3>{t("Create content and invite participants")}</h3>
                <p>
                  {t(
                    "Create a course, edit its content, then publish. Send personal exam links to guests.",
                  ) + " "}
                </p>
              </>
            )}
            <div className="notice">
              {t(signIn.password
                ? "Contact your training administrator to change permissions, reset a password or adjust exam attempts."
                : "Contact your training administrator to change permissions or adjust exam attempts.") + " "}
            </div>
          </div>
        </Modal>
      )}
    </div>
    </CurrentUserContext.Provider></AccessContext.Provider>
  );
}
