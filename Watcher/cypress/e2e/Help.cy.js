// Help menu of the sidebar: the tour of the page, the documentation, the API, the support. All API calls are mocked.
describe('Help menu', () => {
  const USER = { id: 1, username: 'analyst', first_name: 'Ana', last_name: 'Lyst', email: '', is_superuser: false, is_staff: false, groups: [], permissions: [] };
  const DOCS = 'https://thalesgroup-cert.github.io/Watcher/';
  const BUTTON = 'aside[aria-label="Sidebar"] button[aria-label="Help"]';
  const MENU = '[role="menu"]';

  const open = (path, config = {}) => {
    cy.intercept('GET', '/api/config/', { statusCode: 200, body: config });
    cy.visit(`/#${path}`, { onBeforeLoad: (win) => { win.document.cookie = 'session_active=1'; } });
    cy.get(BUTTON, { timeout: 20000 }).should('be.visible').click();
    cy.get(MENU).should('be.visible');
  };

  beforeEach(() => {
    cy.on('uncaught:exception', () => false);
    cy.intercept('GET', '/api/**', { statusCode: 200, body: { results: [], next: null, previous: null } });
    cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
    cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: 'bootstrap', preferences: {}, avatar_color: null } });
  });

  it('offers the tour of the page, then the documentation and the API', () => {
    open('/website_monitoring', { watcher_docs_url: DOCS });
    cy.contains(`${MENU} li`, 'Take the tour of this page').should('be.visible');
    cy.contains(`${MENU} a`, 'Documentation').should('have.attr', 'href', DOCS);
    cy.contains(`${MENU} a`, 'API Docs').should('have.attr', 'href', '/api/docs/');
  });

  it('opens the documentation site set for the instance', () => {
    open('/website_monitoring', { watcher_docs_url: 'https://wiki.example.org/watcher/' });
    cy.contains(`${MENU} a`, 'Documentation').should('have.attr', 'href', 'https://wiki.example.org/watcher/');
  });

  it('writes to the support with the page when an address is set', () => {
    open('/website_monitoring', { watcher_support_email: 'cert@example.org' });
    cy.contains(`${MENU} a`, 'Contact support').should('have.attr', 'href').and('match', /^mailto:cert@example\.org\?subject=Watcher%3A%20Website%20Monitoring&body=Page%3A/);
  });

  it('has no support line without an address', () => {
    open('/website_monitoring');
    cy.contains(`${MENU} a`, 'Contact support').should('not.exist');
  });

  it('opens the search window', () => {
    open('/website_monitoring');
    cy.contains(`${MENU} li`, 'Search and commands').click();
    cy.get('[data-testid="search-dialog"]').should('be.visible');
  });

  it('starts the tour of the page', () => {
    open('/website_monitoring');
    cy.contains(`${MENU} li`, 'Take the tour of this page').click();
    cy.get('.driver-popover', { timeout: 10000 }).should('be.visible');
  });
});
