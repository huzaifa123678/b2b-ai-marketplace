import React, {
  createContext,
  lazy,
  useContext,
  type ComponentType,
  type ReactNode,
} from "react";
import { Link, useLocation } from "react-router-dom";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { getDashboardPathForRole, useAuth } from "../context/AuthContext";
import { Navbar } from "./Navbar";

const LazyRetryEpochContext = createContext(0);

/**
 * Wrap a dynamic route loader so that incrementing the retry epoch creates a fresh
 * React.lazy instance instead of re-throwing a previously cached rejected import promise.
 */
export function createLazyRoute(
  loader: () => Promise<{ default: ComponentType }>
): ComponentType {
  let cachedEpoch = -1;
  let LazyComponent: React.LazyExoticComponent<ComponentType> | null = null;

  return function LazyRouteWrapper() {
    const epoch = useContext(LazyRetryEpochContext);
    if (!LazyComponent || cachedEpoch !== epoch) {
      cachedEpoch = epoch;
      LazyComponent = lazy(loader);
    }
    const Target = LazyComponent;
    return <Target />;
  };
}

interface RouteErrorFallbackProps {
  retryCount: number;
  onRetry: () => void;
  onRefreshPage: () => void;
}

function RouteErrorFallback({
  retryCount,
  onRetry,
  onRefreshPage,
}: RouteErrorFallbackProps) {
  const { user, isAuthenticated } = useAuth();
  const homePath =
    isAuthenticated && user ? getDashboardPathForRole(user.role) : "/";
  const homeLabel =
    isAuthenticated && user ? "Back to Dashboard" : "Back to Home";

  return (
    <div className="min-h-screen bg-slate-50">
      <Navbar />
      <main className="mx-auto max-w-2xl px-4 py-12 sm:px-6 lg:px-8">
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-white p-6 shadow-sm"
        >
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-rose-50 text-rose-700">
              <AlertTriangle className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <h1 className="text-lg font-bold text-slate-900">
                Unable to load this page
              </h1>
              <p className="mt-1 text-sm text-slate-600">
                A network interruption or application update prevented this view
                from loading. Your session and navigation remain active.
              </p>
              {retryCount > 0 && (
                <p className="mt-2 text-xs font-medium text-rose-700">
                  The fresh retry did not complete. Use Refresh Page to load the
                  latest application assets, or choose another section from the
                  navigation bar.
                </p>
              )}
              <div className="mt-5 flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={onRetry}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-brand-800"
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  Retry
                </button>
                <button
                  type="button"
                  onClick={onRefreshPage}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-50"
                >
                  Refresh Page
                </button>
                <Link
                  to={homePath}
                  className="inline-flex items-center rounded-lg px-3 py-2 text-sm font-semibold text-brand-700 hover:bg-brand-50"
                >
                  {homeLabel}
                </Link>
              </div>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}

interface InnerProps {
  locationKey: string;
  onRefreshPage?: () => void;
  children: ReactNode;
}

interface InnerState {
  hasError: boolean;
  retryEpoch: number;
  retryCount: number;
}

class RouteErrorBoundaryInner extends React.Component<InnerProps, InnerState> {
  state: InnerState = {
    hasError: false,
    retryEpoch: 0,
    retryCount: 0,
  };

  static getDerivedStateFromError(): Partial<InnerState> {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: InnerProps) {
    if (this.state.hasError && prevProps.locationKey !== this.props.locationKey) {
      this.setState((prev) => ({
        hasError: false,
        retryEpoch: prev.retryEpoch + 1,
        retryCount: 0,
      }));
    }
  }

  private handleRetry = () => {
    this.setState((prev) => ({
      hasError: false,
      retryEpoch: prev.retryEpoch + 1,
      retryCount: prev.retryCount + 1,
    }));
  };

  private handleRefreshPage = () => {
    if (this.props.onRefreshPage) {
      this.props.onRefreshPage();
      return;
    }
    window.location.reload();
  };

  render() {
    if (this.state.hasError) {
      return (
        <RouteErrorFallback
          retryCount={this.state.retryCount}
          onRetry={this.handleRetry}
          onRefreshPage={this.handleRefreshPage}
        />
      );
    }

    return (
      <LazyRetryEpochContext.Provider value={this.state.retryEpoch}>
        {this.props.children}
      </LazyRetryEpochContext.Provider>
    );
  }
}

export function RouteErrorBoundary({
  children,
  onRefreshPage,
}: {
  children: ReactNode;
  onRefreshPage?: () => void;
}) {
  const location = useLocation();
  const locationKey = `${location.pathname}${location.search}${location.hash}`;
  return (
    <RouteErrorBoundaryInner
      locationKey={locationKey}
      onRefreshPage={onRefreshPage}
    >
      {children}
    </RouteErrorBoundaryInner>
  );
}
