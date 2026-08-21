import { describe, expect, it } from 'vitest';

import { accountsRoute, overviewRoute, parseRoute, routeUrl } from './routes';

describe('app routes', () => {
  it('maps main views to stable URLs', () => {
    expect(routeUrl({ ...overviewRoute(), view: 'transactions' })).toBe('/transactions');
    expect(parseRoute('/planning').view).toBe('planning');
    expect(parseRoute('/accounts')).toEqual(accountsRoute());
    expect(routeUrl(accountsRoute())).toBe('/accounts');
    expect(parseRoute('/')).toEqual(overviewRoute());
  });

  it('round trips account details', () => {
    const route = parseRoute('/accounts/account%201');
    expect(route.view).toBe('accounts');
    expect(route.accountId).toBe('account 1');
    expect(routeUrl(route)).toBe('/accounts/account%201');
  });

  it('preserves investment account and importer state', () => {
    const route = parseRoute('/investments', '?account=fidelity&import=1');
    expect(route.investmentFilter).toBe('fidelity');
    expect(route.statementImportOpen).toBe(true);
    expect(routeUrl(route)).toBe('/investments?account=fidelity&import=1');
  });
});
