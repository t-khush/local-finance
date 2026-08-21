export type View = 'overview' | 'accounts' | 'investments' | 'planning' | 'transactions' | 'connections';

export type AppRoute = {
  view: View;
  accountId: string | null;
  investmentFilter: string;
  statementImportOpen: boolean;
};

export const overviewRoute = (): AppRoute => ({
  view: 'overview',
  accountId: null,
  investmentFilter: 'all',
  statementImportOpen: false,
});

export const accountsRoute = (): AppRoute => ({
  ...overviewRoute(),
  view: 'accounts',
});

export function parseRoute(pathname: string, search = ''): AppRoute {
  const parts = pathname.split('/').filter(Boolean);
  if (parts[0] === 'accounts') {
    if (!parts[1]) return accountsRoute();
    let accountId: string;
    try {
      accountId = decodeURIComponent(parts[1]);
    } catch {
      return overviewRoute();
    }
    return { ...accountsRoute(), accountId };
  }
  if (parts[0] === 'investments') {
    const params = new URLSearchParams(search);
    return {
      view: 'investments',
      accountId: null,
      investmentFilter: params.get('account') || 'all',
      statementImportOpen: params.get('import') === '1',
    };
  }
  if (parts[0] === 'planning' || parts[0] === 'transactions' || parts[0] === 'connections') {
    return {
      ...overviewRoute(),
      view: parts[0],
    };
  }
  return overviewRoute();
}

export function routeUrl(route: AppRoute): string {
  if (route.accountId) return `/accounts/${encodeURIComponent(route.accountId)}`;
  if (route.view === 'investments') {
    const params = new URLSearchParams();
    if (route.investmentFilter !== 'all') params.set('account', route.investmentFilter);
    if (route.statementImportOpen) params.set('import', '1');
    const query = params.toString();
    return `/investments${query ? `?${query}` : ''}`;
  }
  return `/${route.view}`;
}
