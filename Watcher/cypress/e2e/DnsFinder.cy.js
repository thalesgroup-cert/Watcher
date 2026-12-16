// DNS threats module: triage (KPI quick filters, filters / sort in the URL, drawer with status changes, edit, export
// to Legitimate Domains, bulk status), watched domains and keywords, Insights. All API calls are mocked.
describe('DNS threats', () => {
  const USER = { id: 1, username: 'analyst', first_name: 'Ana', last_name: 'Lyst', email: '', is_superuser: true, is_staff: false, groups: [], permissions: [] };
  const DNS = '/api/dns_finder/';
  const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString().slice(0, 19);

  const threat = (id, overrides = {}) => ({
    id, source: 'dnstwist', domain_name: `acrne-${id}.com`, corporate_dns: 'acme.com', corporate_keyword: null,
    status: 'pending', comments: null, created_at: ago(id), misp_event_uuid: [], monitored: false, legitimate: false,
    technical_details: { fuzzer: 'homoglyph', issuer: null, san_list: null, provider: null, cname_target: null, http_status_code: null, last_checked_at: null, dns_twisted_id: 100 + id },
    ...overrides,
  });
  const THREATS = [
    threat(1),
    threat(2, {
      source: 'certstream_keyword', domain_name: 'acme-login.net', corporate_dns: null, corporate_keyword: 'acme', status: 'suspected',
      technical_details: { fuzzer: null, issuer: "Let's Encrypt", san_list: ['acme-login.net', 'www.acme-login.net'], provider: null, cname_target: null, http_status_code: null, last_checked_at: null, dns_twisted_id: 102 },
    }),
    threat(3, {
      source: 'subdomain_takeover', domain_name: 'old.acme.com', status: 'confirmed', monitored: true,
      technical_details: { fuzzer: null, issuer: null, san_list: null, provider: 'Amazon S3', cname_target: 'bucket.s3.amazonaws.com', http_status_code: 404, last_checked_at: ago(30), suspicious_verdict: 'Dangerous', suspicious_analyzed_at: ago(120), dns_twisted_id: 103 },
    }),
  ];
  const DOMAINS = [{ id: 7, domain_name: 'acme.com', created_at: ago(9000), last_event: null, threats_count: 2, open_threats_count: 2, takeover_count: 1, last_threat_at: ago(1) }];
  const KEYWORDS = [{ id: 8, name: 'acme', created_at: ago(9000), last_event: null, threats_count: 1, open_threats_count: 1, last_threat_at: ago(2) }];
  const STATS = {
    openAlerts: 3, confirmedAlerts: 1, openTakeover: 1, totalAlerts: 3, newToday: 3, newThisWeek: 3, totalDnsMonitored: 1, totalKeywords: 1,
    byStatus: { pending: 1, suspected: 1, confirmed: 1 }, bySource: { dnstwist: 1, certstream_keyword: 1, subdomain_takeover: 1 },
    perDay: Array.from({ length: 30 }, (_, i) => ({ date: new Date(Date.now() - (29 - i) * 86_400_000).toISOString().slice(0, 10), dnstwist: i % 3, certstream_keyword: i % 2, subdomain_takeover: 0 })),
    topIssuers: [{ name: "Let's Encrypt", count: 1 }], topFuzzers: [{ name: 'homoglyph', count: 1 }],
  };
  const page = (results) => ({ count: results.length, next: null, previous: null, results });

  beforeEach(() => {
    cy.on('uncaught:exception', () => false);
    cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
    cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: 'bootstrap', preferences: {}, avatar_color: null } });
    cy.intercept('GET', `${DNS}threats_monitored/?*`, { statusCode: 200, body: page(THREATS) }).as('threats');
    THREATS.forEach((t) => cy.intercept('GET', `${DNS}threats_monitored/${t.id}/`, { statusCode: 200, body: t }));
    cy.intercept('GET', `${DNS}dns_monitored/?*`, { statusCode: 200, body: page(DOMAINS) }).as('domains');
    cy.intercept('GET', `${DNS}keyword_monitored/?*`, { statusCode: 200, body: page(KEYWORDS) }).as('keywords');
    cy.intercept('GET', `${DNS}dns_monitored/7/`, { statusCode: 200, body: DOMAINS[0] });
    cy.intercept('GET', `${DNS}dns_monitored/statistics/`, { statusCode: 200, body: STATS });
    cy.intercept('GET', '/api/timeline/events/?*', { statusCode: 200, body: [] }).as('history');
    cy.visit('/#/dns_finder', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
    cy.get('[data-testid="threat-row"]', { timeout: 20000 }).should('have.length', 3);
  });

  describe('threats', () => {

    it('opens on the open threats and describes each one', () => {
      cy.wait('@threats').its('request.url').should('include', 'status=open').and('include', 'page_size=25');
      cy.contains('button', 'Open').should('have.attr', 'aria-pressed', 'true').and('contain', '3');
      cy.get('[data-testid="threat-row"]').eq(0).should('contain', 'homoglyph variant').and('contain', 'Look-alike').and('contain', 'acme.com');
      cy.get('[data-testid="threat-row"]').eq(1).should('contain', "Let's Encrypt - 2 names on the certificate").and('contain', 'Suspected');
      cy.get('[data-testid="threat-row"]').eq(2).should('contain', 'Amazon S3 - CNAME bucket.s3.amazonaws.com').and('contain', 'Takeover risk');
    });

    it('filters from the KPI cards, the toolbar and the column headers, all kept in the URL', () => {
      cy.wait('@threats'); // the request of the first display, so that the next waits are the ones of the filters
      cy.contains('button', 'Takeover risks').click();
      cy.wait('@threats').its('request.url').should('include', 'source=subdomain_takeover').and('include', 'status=open');
      cy.contains('button', 'Clear').click();
      cy.location('hash').should('eq', '#/dns_finder');

      cy.get('input[aria-label="Search threats"]').type('acme');
      cy.wait('@threats').its('request.url').should('include', 'search=acme');
      cy.get('[role="combobox"]').eq(0).click();
      cy.contains('[role="option"]', 'False positive').click();
      cy.wait('@threats').its('request.url').should('include', 'status=false_positive');
      cy.get('[role="combobox"]').eq(2).click();
      cy.contains('[role="option"]', 'acme.com').click();
      cy.wait('@threats').its('request.url').should('include', 'corporate_dns=acme.com');
      cy.location('hash').should('include', 'asset=d%3Aacme.com');
      cy.contains('th [role="button"]', 'Source').click();
      cy.wait('@threats').its('request.url').should('include', 'ordering=source');
    });

    it('opens a threat with its detection details and merged history', () => {
      cy.get('[data-testid="threat-row"]').eq(2).click();
      cy.location('hash').should('include', 'threat=3');
      cy.get('.MuiDrawer-paper').within(() => {
        cy.contains('#threat-drawer-title', 'old.acme.com');
        cy.contains('Subdomain pointing to a resource');
        cy.contains('bucket.s3.amazonaws.com');
        cy.contains('404');
        cy.contains('In Website Monitoring');
        // What Suspicious already judged about the domain
        cy.get('[data-testid="threat-suspicious"]').should('contain', 'Seen in a reported phishing').and('contain', 'Dangerous');
        cy.contains('[role="group"][aria-label="Status"] button', 'Confirmed').should('have.attr', 'aria-pressed', 'true');
      });
      // `should` retries until both histories have been asked for.
      cy.get('@history.all').should((calls) => {
        const urls = calls.map((c) => c.request.url).join(' ');
        expect(urls).to.include('content_type=dns_finder.alert').and.include('content_type=dns_finder.dnstwisted');
      });
    });

    describe('certificate', () => {
      const FP = Array.from({ length: 32 }, () => 'AB').join(':');
      const day = (offset) => new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 19) + 'Z';
      const cert = (extra = {}) => ({
        issuer: 'Example CA', not_before: day(-3), not_after: day(87), validity_days: 90, serial_number: '0A1B2C3D', fingerprint: FP,
        wildcard: true, san_list: ['old.acme.com', 'www.old.acme.com', 'a.acme.com', 'b.acme.com', 'c.acme.com', 'd.acme.com', 'e.acme.com', 'f.acme.com'],
        san_count: 8, ct_log: 'Example Log 2026', seen: day(-3), ...extra,
      });
      const open = (info) => {
        cy.intercept('GET', `${DNS}threats_monitored/3/`, { statusCode: 200, body: { ...THREATS[2], technical_details: { ...THREATS[2].technical_details, cert_info: info } } });
        cy.get('[data-testid="threat-row"]').eq(2).click();
        cy.get('.MuiDrawer-paper').contains('#threat-drawer-title', 'old.acme.com');
      };

      it('shows the certificate of a takeover alert, and the issuer it replaced', () => {
        open({ current: cert(), previous: cert({ issuer: 'Old CA', not_before: day(-95), serial_number: '01' }) });
        cy.get('.MuiDrawer-paper').within(() => {
          cy.contains('dt', 'Certificate');
          cy.contains('dt', 'Issuer').next().should('have.text', 'Example CA · wildcard');
          cy.contains('dt', 'Issued').next().should('contain', '3 days ago').and('contain', 'valid 90 days');
          cy.get('[data-testid="cert-issuer-change"]').should('contain', 'Old CA').and('contain', 'until');
          // The other names, without the domain itself: three, then how many more
          cy.contains('dt', 'Also on it').next().should('contain', 'www.old.acme.com').and('contain', '+4 more').and('not.contain', 'e.acme.com');
          // What an analyst rarely needs stays out of the page: it stays in the alert
          for (const label of ['Serial', 'Fingerprint', 'Seen in', 'Expires', 'Validity', 'Wildcard', 'Details']) cy.contains('dt', label).should('not.exist');
        });
      });

      it('does not call a renewal by the same issuer a change', () => {
        open({ current: cert(), previous: cert({ not_before: day(-95), serial_number: '01' }) });
        cy.get('.MuiDrawer-paper').contains('dt', 'Issuer');
        cy.get('[data-testid="cert-issuer-change"]').should('not.exist');
        cy.contains('dt', 'Previous issuer').should('not.exist');
      });

      it('hides the lines it knows nothing about', () => {
        open({ current: { issuer: 'Example CA', san_list: ['old.acme.com'], san_count: 1 }, previous: null });
        cy.get('.MuiDrawer-paper').within(() => {
          cy.contains('dt', 'Issuer');
          for (const label of ['Issued', 'Previous issuer', 'Also on it']) {
            cy.contains('dt', label).should('not.exist');
          }
        });
      });

      it('shows nothing for an alert with no certificate', () => {
        cy.get('[data-testid="threat-row"]').eq(0).click();
        cy.get('.MuiDrawer-paper').contains('#threat-drawer-title', 'acrne-1.com');
        cy.contains('dt', 'Certificate').should('not.exist');
      });

      it('shows the issuer and the names of an older keyword alert', () => {
        cy.get('[data-testid="threat-row"]').eq(1).click();
        cy.get('.MuiDrawer-paper').within(() => {
          cy.contains('#threat-drawer-title', 'acme-login.net');
          cy.contains('dt', 'Issuer').next().should('have.text', "Let's Encrypt");
          cy.contains('dt', 'Also on it').next().should('contain', 'www.acme-login.net');
        });
      });
    });

    it('says nothing about Suspicious for a domain it does not know', () => {
      cy.get('[data-testid="threat-row"]').eq(0).click();
      cy.get('.MuiDrawer-paper').contains('#threat-drawer-title', 'acrne-1.com');
      cy.get('[data-testid="threat-suspicious"]').should('not.exist');
      // In the list, only the domain Suspicious knows carries the mark
      cy.get('[data-testid="threat-suspicious-chip"]').should('have.length', 1).and('contain', 'Phishing: Dangerous');
    });

    it('resolving a threat moves on to the next one', () => {
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      cy.get('[data-testid="threat-row"]').first().click();
      cy.get('.MuiDrawer-paper').contains('[role="group"][aria-label="Status"] button', 'Resolved').click();
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'resolved' });
      cy.location('hash').should('include', 'threat=2');
    });

    it('edits the technical details and the comments', () => {
      cy.intercept('PATCH', `${DNS}dns_twisted/101/`, { statusCode: 200, body: {} }).as('twisted');
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('alert');
      cy.get('[data-testid="threat-row"]').first().click();
      cy.get('.MuiDrawer-paper').contains('button', 'Edit').click();
      // The drawer is a dialog too: only the edit form is meant.
      cy.get('[role="dialog"]:not(.MuiDrawer-paper)').within(() => {
        cy.get('input[name="fuzzer"]').clear().type('bitsquatting');
        cy.get('textarea[name="comments"]').type('Parked page');
        cy.contains('button', 'Save').click();
      });
      cy.wait('@twisted').its('request.body').should('deep.equal', { fuzzer: 'bitsquatting' });
      cy.wait('@alert').its('request.body').should('deep.equal', { comments: 'Parked page' });
    });

    it('exports to Legitimate Domains, then resolves the threat', () => {
      cy.intercept('POST', '/api/common/legitimate_domains/', (req) => req.reply({ statusCode: 201, body: { id: 50, ...req.body } })).as('legit');
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      cy.get('[data-testid="threat-row"]').first().click();
      cy.get('.MuiDrawer-paper').contains('button', 'Export').click();
      cy.contains('[role="menuitem"]', 'To Legitimate Domains').click();
      cy.get('[role="dialog"] textarea').first().should('have.value', `[${new Date().toISOString().slice(0, 10)}] Exported from DNS Threats - Monitored domain: acme.com - homoglyph technique`);
      cy.get('[role="dialog"]').contains('button', 'Add to Legitimate Domains').click();
      cy.wait('@legit').its('request.body').should('include', { domain_name: 'acrne-1.com' });
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'resolved' });
    });

    it('offers Website Monitoring only for domains not monitored yet', () => {
      cy.get('[data-testid="threat-row"]').eq(2).click();
      cy.get('.MuiDrawer-paper').contains('button', 'Export').click();
      cy.contains('[role="menuitem"]', 'To Website Monitoring').should('have.attr', 'aria-disabled', 'true').and('contain', 'Already monitored');
    });

    it('sets the status of the selection in bulk', () => {
      cy.intercept('POST', `${DNS}alert/bulk_update/`, {
        statusCode: 200,
        body: { succeeded: 3, skipped: 0, errors: 0, ok_status: 'updated', results: THREATS.map((t) => ({ value: t.domain_name, status: 'updated', reason: '', id: t.id })) },
      }).as('bulk');
      cy.get('input[aria-label="Select the threats of this page"]').check();
      cy.get('[role="region"][aria-label="Selection"]').contains('button', 'Set status').click();
      cy.contains('[role="menuitem"]', 'False positive').click();
      cy.wait('@bulk').its('request.body').should('deep.equal', { ids: [1, 2, 3], changes: { status: 'false_positive' } });
      cy.contains('[role="dialog"]', '3 updated').contains('button', 'Close').click();
    });
  });

  describe('TheHive question on suspected and confirmed', () => {
    const check = (rows) => cy.intercept('POST', `${DNS}alert/thehive_check/`, { statusCode: 200, body: { results: rows } }).as('check');
    const PREVIEW = { title: 'New Twisted DNS found (manual) - acrne-1[.]com', severity: 1 };
    const NO_TICKET = (id) => ({ id, ticket: null, can_create: true, reason: null, preview: PREVIEW });
    const pickConfirmed = () => {
      cy.get('[data-testid="threat-row"]').first().click();
      // The sheet asks for the ticket as it opens, before any status is chosen
      cy.wait('@check').its('request.body').should('deep.equal', { ids: [1] });
      cy.get('.MuiDrawer-paper').contains('[role="group"][aria-label="Status"] button', 'Confirmed').click();
    };

    it('asks, then creates the TheHive alert with the status change', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: { thehive: { action: 'created', message: 'TheHive alert created.' } } }).as('status');
      pickConfirmed();
      cy.wait('@check').its('request.body').should('deep.equal', { ids: [1], status: 'confirmed' });
      // What is sent: the domain, the new status, the source, the severity and the title with "(manual)"
      cy.contains('[role="dialog"]', 'Create a TheHive alert for this alert?').within(() => {
        cy.contains('No TheHive ticket exists for acrne-1.com.');
        cy.contains('Domain').parent().should('contain', 'acrne-1.com');
        cy.contains('New status').parent().should('contain', 'Confirmed');
        cy.contains('Source').parent().should('contain', 'Look-alike');
        cy.contains('Severity').parent().should('contain', 'Low');
        cy.contains('TheHive alert title').parent().should('contain', 'New Twisted DNS found (manual) - acrne-1[.]com');
        cy.contains('button', 'Create').click();
      });
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed', create_thehive_alert: true });
      cy.contains('TheHive alert created.').should('be.visible');
    });

    it('adds the note of the analyst, and Enter creates the alert', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      pickConfirmed();
      cy.wait('@check');
      cy.contains('label', 'Why? (optional)');
      cy.get('[role="dialog"]').contains('0/500');
      cy.get('[role="dialog"] textarea').first().type('Seen on a kit.{enter}Second line');
      // Enter in the note adds a line: the dialog stays
      cy.get('[role="dialog"]').should('contain', 'Create a TheHive alert');
      cy.get('[role="dialog"] textarea').first().type('{ctrl}{enter}');
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed', create_thehive_alert: true, create_thehive_note: 'Seen on a kit.\nSecond line' });
    });

    it('creates on Enter when the focus is not in the note', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      pickConfirmed();
      cy.wait('@check');
      cy.contains('[role="dialog"]', 'Create a TheHive alert').contains('button', 'Create').should('be.focused');
      cy.focused().type('{enter}');
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed', create_thehive_alert: true });
    });

    it('changes the status only on Escape', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      pickConfirmed();
      cy.wait('@check');
      cy.get('[role="dialog"] textarea').first().type('Not sent{esc}');
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed' });
      cy.contains('Create a TheHive alert').should('not.exist');
    });

    it('gives the link of the new TheHive alert in the message', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: { thehive: { action: 'created', message: 'TheHive alert created.', url: 'https://thehive.example/alerts/~42/details' } } }).as('status');
      pickConfirmed();
      cy.wait('@check');
      cy.contains('[role="dialog"]', 'Create a TheHive alert').contains('button', 'Create').click();
      cy.wait('@status');
      cy.contains('a', 'Alert #42').should('have.attr', 'href', 'https://thehive.example/alerts/~42/details').and('have.attr', 'target', '_blank');
    });

    it('shows what TheHive does for each alert of a selection once it is done', () => {
      check([NO_TICKET(1), { id: 2, ticket: { type: 'alert', id: '~7', url: 'https://thehive.example/alerts/~7/details' }, can_create: false, reason: 'A TheHive ticket exists' }, NO_TICKET(3)]);
      cy.intercept('POST', `${DNS}alert/bulk_update/`, {
        statusCode: 200,
        body: {
          succeeded: 3, skipped: 0, errors: 0, ok_status: 'updated',
          results: [
            { value: 'acrne-1.com', status: 'updated', reason: 'TheHive alert created.', id: 1, thehive: 'created', thehive_url: 'https://thehive.example/alerts/~50/details' },
            { value: 'acme-login.net', status: 'updated', reason: 'Ticket commented.', id: 2, thehive: 'commented', thehive_url: 'https://thehive.example/alerts/~7/details' },
            { value: 'old.acme.com', status: 'updated', reason: 'skipped: limit', id: 3, thehive: 'skipped' },
          ],
        },
      }).as('bulk');
      cy.get('input[aria-label="Select the threats of this page"]').check();
      cy.get('[role="region"][aria-label="Selection"]').contains('button', 'Set status').click();
      cy.contains('[role="menuitem"]', 'Confirmed').click();
      cy.wait('@check');
      cy.contains('[role="dialog"]', 'Create TheHive alerts').contains('button', 'Create').click();
      cy.wait('@bulk');
      cy.get('[data-testid="bulk-thehive-summary"]').should('contain', '1 created').and('contain', '1 commented').and('contain', '1 skipped');
      cy.contains('[role="dialog"] tr', 'acrne-1.com').should('contain', 'created').and('contain', 'TheHive alert created.').find('a').should('have.attr', 'href', 'https://thehive.example/alerts/~50/details');
      cy.contains('[role="dialog"] tr', 'old.acme.com').should('contain', 'skipped').and('contain', 'skipped: limit');
    });

    it('says in the sheet whether the alert has a TheHive ticket', () => {
      check([{ id: 1, ticket: { type: 'alert', id: '~42', url: 'https://thehive.example/alerts/~42/details' }, can_create: false, reason: 'A TheHive ticket exists' }]);
      cy.get('[data-testid="threat-row"]').first().click();
      cy.wait('@check').its('request.body').should('deep.equal', { ids: [1] });
      cy.get('[data-testid="thehive-indicator"]').should('contain', 'Alert #42').find('a').should('have.attr', 'href', 'https://thehive.example/alerts/~42/details');
    });

    it('says "no ticket" in the sheet, and nothing when TheHive is off', () => {
      check([NO_TICKET(1)]);
      cy.get('[data-testid="threat-row"]').first().click();
      cy.wait('@check');
      // A pending alert has nothing to send yet: "Not sent", no logo and no Send link
      cy.get('[data-testid="thehive-indicator"]').should('have.text', 'Not sent').find('img').should('not.exist');
      check([{ id: 2, ticket: null, can_create: false, reason: 'TheHive is off' }]);
      cy.get('.MuiDrawer-paper button[aria-label="Next threat"]').click();
      cy.wait('@check').its('request.body').should('deep.equal', { ids: [2] });
      cy.get('[data-testid="thehive-indicator"]').should('not.exist');
    });

    describe('TheHive entry of the Export menu', () => {
      const openExport = () => cy.get('.MuiDrawer-paper').contains('button', 'Export').click();

      it('sends a suspected alert without ticket, the status kept', () => {
        check([NO_TICKET(2)]);
        cy.intercept('PATCH', `${DNS}alert/2/`, { statusCode: 200, body: { thehive: { action: 'created', message: 'TheHive alert created.', url: 'https://thehive.example/alerts/~43/details' } } }).as('send');
        cy.get('[data-testid="threat-row"]').eq(1).click();
        cy.wait('@check');
        cy.get('[data-testid="thehive-indicator"]').should('have.text', 'Not sent');
        openExport();
        cy.get('[data-testid="export-thehive"]').should('contain', 'To TheHive').and('contain', 'Create the alert').find('img').should('not.exist');
        cy.get('[data-testid="export-thehive"]').click();
        cy.contains('[role="dialog"]', 'Create a TheHive alert').contains('button', 'No').click();
        cy.get('@send.all').should('have.length', 0);
        openExport();
        cy.get('[data-testid="export-thehive"]').click();
        cy.contains('[role="dialog"]', 'Create a TheHive alert').contains('button', 'Create').click();
        cy.wait('@send').its('request.body').should('deep.equal', { status: 'suspected', create_thehive_alert: true });
      });

      it('comments the existing ticket like any export, with no new alert', () => {
        check([{ id: 2, ticket: { type: 'alert', id: '~42', url: 'https://thehive.example/alerts/~42/details' }, can_create: false, reason: 'A TheHive ticket exists', preview: null }]);
        cy.intercept('PATCH', `${DNS}alert/2/`, { statusCode: 200, body: { thehive: { action: 'commented', message: 'Ticket commented.', url: 'https://thehive.example/alerts/~42/details' } } }).as('again');
        cy.get('[data-testid="threat-row"]').eq(1).click();
        cy.wait('@check');
        openExport();
        cy.get('[data-testid="export-thehive"]').should('contain', 'To TheHive').and('contain', 'Already in TheHive (Alert #42)').click();
        cy.wait('@again').its('request.body').should('deep.equal', { status: 'suspected', create_thehive_alert: true });
        cy.contains('Create a TheHive alert').should('not.exist');
      });

      it('is disabled, with a hint, for another status', () => {
        check([NO_TICKET(1)]);
        cy.get('[data-testid="threat-row"]').first().click();
        cy.wait('@check');
        openExport();
        cy.get('[data-testid="export-thehive"]').should('have.attr', 'aria-disabled', 'true');
        cy.get('[data-testid="export-thehive"]').parent().trigger('mouseover');
        cy.contains('Set Suspected or Confirmed first').should('be.visible');
      });
    });

    it('changes the status only when the answer is No', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      pickConfirmed();
      cy.contains('[role="dialog"]', 'Create a TheHive alert for this alert?').contains('button', 'No').click();
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed' });
    });

    it('does not ask when a TheHive ticket exists', () => {
      check([{ id: 1, ticket: { type: 'case', id: '~42' }, can_create: false, reason: 'A TheHive ticket exists' }]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: { thehive: { action: 'commented', message: 'Ticket commented.' } } }).as('status');
      pickConfirmed();
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed' });
      cy.contains('Create a TheHive alert').should('not.exist');
    });

    it('does not ask when TheHive is off, and says so', () => {
      check([{ id: 1, ticket: null, can_create: false, reason: 'TheHive is off' }]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: {} }).as('status');
      pickConfirmed();
      cy.wait('@status').its('request.body').should('deep.equal', { status: 'confirmed' });
      cy.contains('TheHive is off, no alert created.').should('be.visible');
    });

    it('keeps the status and says why when TheHive does not take the alert', () => {
      check([NO_TICKET(1)]);
      cy.intercept('PATCH', `${DNS}alert/1/`, { statusCode: 200, body: { thehive: { action: 'failed', message: 'TheHive did not accept the alert.' } } }).as('status');
      pickConfirmed();
      cy.contains('[role="dialog"]', 'Create a TheHive alert').contains('button', 'Create').click();
      cy.wait('@status');
      cy.contains('TheHive alert not created: TheHive did not accept the alert. The status was saved.').should('be.visible');
    });

    it('asks once for a selection, and counts the alerts without a ticket', () => {
      check([NO_TICKET(1), { id: 2, ticket: { type: 'alert', id: '~7' }, can_create: false, reason: 'A TheHive ticket exists' }, NO_TICKET(3)]);
      cy.intercept('POST', `${DNS}alert/bulk_update/`, {
        statusCode: 200,
        body: { succeeded: 3, skipped: 0, errors: 0, ok_status: 'updated', results: THREATS.map((t) => ({ value: t.domain_name, status: 'updated', reason: '', id: t.id })) },
      }).as('bulk');
      cy.get('input[aria-label="Select the threats of this page"]').check();
      cy.get('[role="region"][aria-label="Selection"]').contains('button', 'Set status').click();
      cy.contains('[role="menuitem"]', 'Confirmed').click();
      cy.wait('@check').its('request.body').should('deep.equal', { ids: [1, 2, 3], status: 'confirmed' });
      cy.contains('[role="dialog"]', 'Create TheHive alerts for 2 alerts?').within(() => {
        cy.contains('2 of 3 selected alerts have no TheHive ticket. The others get a comment.');
        cy.contains('TheHive alerts created').parent().should('contain', '2');
        cy.contains('Tickets commented').parent().should('contain', '1');
        cy.contains('button', 'Create').click();
      });
      cy.wait('@bulk').its('request.body').should('deep.equal', { ids: [1, 2, 3], changes: { status: 'confirmed', create_thehive_alert: true } });
    });
  });

  describe('watched assets', () => {
    it('lists the monitored domains with their counters and links one to its takeover risks', () => {
      cy.contains('[role="tab"]', 'Monitored domains').click();
      cy.location('hash').should('include', 'tab=domains');
      cy.get('[data-testid="asset-row"]').first().should('contain', 'acme.com');
      // The requests of the first display: the asset filter of the threats tab, then the list of this tab.
      cy.wait('@domains');
      cy.wait('@domains');
      cy.contains('th [role="button"]', 'Takeover risks').click();
      cy.wait('@domains').its('request.url').should('include', 'ordering=takeover_count');
      cy.get('[data-testid="asset-row"]').first().click();
      cy.location('hash').should('include', 'did=7');
      cy.get('.MuiDrawer-paper').contains('button', 'Show the takeover risks').click();
      cy.location('hash').should('include', 'asset=d%3Aacme.com').and('include', 'source=subdomain_takeover').and('not.include', 'tab=');
    });

    it('adds several keywords at once', () => {
      cy.intercept('POST', `${DNS}keyword_monitored/bulk_create/`, {
        statusCode: 200,
        body: { succeeded: 2, skipped: 0, errors: 0, ok_status: 'created', results: [{ value: 'acme', status: 'created', reason: '', id: 9 }, { value: 'acmecorp', status: 'created', reason: '', id: 10 }] },
      }).as('bulkCreate');
      cy.contains('button', 'Watch more').click();
      cy.contains('[role="menuitem"]', 'Keywords').click();
      cy.location('hash').should('include', 'dialog=add-keyword');
      cy.get('[role="dialog"]').within(() => {
        cy.contains('label', 'Add several, one per line').click();
        cy.get('textarea[name="name"]').type('acme\nacmecorp');
        cy.contains('2 keywords detected');
        cy.contains('button', 'Add 2').click();
      });
      cy.wait('@bulkCreate').its('request.body').should('deep.include', { values: 'acme\nacmecorp', dry_run: false });
      cy.contains('[role="dialog"]', '2 created').contains('button', 'Close').click();
    });
  });

  describe('importing a file of domains or keywords', () => {
    // The file chosen through the zone's input, or dropped on the zone: the same in every form
    const choose = (contents, fileName) =>
      cy.get('[data-testid="list-file"]').selectFile({ contents: Cypress.Buffer.from(contents), fileName }, { force: true });
    const many = (n, make) => Array.from({ length: n }, (_, i) => make(i + 1));

      it('reads the domains of a CSV, takes up to 200 and warns about a long list', () => {
        cy.contains('button', 'Watch more').click();
        cy.contains('[role="menuitem"]', 'Domains').click();
        cy.get('[data-testid="file-dropzone"]').should('contain', 'one domain per line - up to 200 domains');
        choose('domain,owner\nacme.com,it\nacme.fr,it\nACME.com,it\n', 'domains.csv');
        cy.get('textarea[name="name"]').should('have.value', 'acme.com\nacme.fr');
        cy.get('[data-testid="import-summary"]').should('contain', 'Read 2 domains from domains.csv (column "domain", 1 repeated value ignored)');
        cy.get('[data-testid="import-warning"]').should('not.exist');
        choose(many(30, (n) => 'brand' + n + '.com').join('\n'), 'thirty.txt');
        cy.get('[data-testid="import-warning"]').should('contain', 'every 2 hours');
        choose(many(201, (n) => 'brand' + n + '.com').join('\n'), 'huge.txt');
        cy.get('[data-testid="import-error"]').should('contain', 'huge.txt has 201 domains').and('contain', 'the most one import takes is 200');
      });

      it('reads the keywords of a file, up to 500', () => {
        cy.contains('button', 'Watch more').click();
        cy.contains('[role="menuitem"]', 'Keywords').click();
        cy.get('[data-testid="file-dropzone"]').should('contain', 'one keyword per line - up to 500 keywords');
        choose('keyword\nacme\nacmecorp\n', 'keywords.txt');
        cy.get('textarea[name="name"]').should('have.value', 'acme\nacmecorp');
        cy.get('[data-testid="import-summary"]').should('contain', 'Read 2 keywords from keywords.txt');
        choose(many(501, (n) => 'kw' + n).join('\n'), 'huge.txt');
        cy.get('[data-testid="import-error"]').should('contain', 'huge.txt has 501 keywords');
      });
    });

  describe('the messages of an addition that fails', () => {
    const openKeywordForm = () => {
      cy.contains('button', 'Watch more').click();
      cy.contains('[role="menuitem"]', 'Keywords').click();
    };

    it('names the keyword and says in plain words that it is already watched', () => {
      cy.intercept('POST', `${DNS}keyword_monitored/`, { statusCode: 400, body: { name: ['keyword monitored with this name already exists.'] } }).as('add');
      openKeywordForm();
      cy.get('[role="dialog"]').within(() => {
        cy.get('input[name="name"]').type('acme');
        cy.contains('button', /^Add$/).click();
      });
      cy.wait('@add');
      cy.get('[data-testid="toast-error"]').should('contain', 'acme: already monitored').and('not.contain', 'already exists');
      // The window stays open: the person can correct the name
      cy.get('[role="dialog"]').should('be.visible');
    });

    it('names the keyword for any other refusal, with the reason of the server', () => {
      cy.intercept('POST', `${DNS}keyword_monitored/`, { statusCode: 400, body: { detail: 'This keyword is too short.' } }).as('add');
      openKeywordForm();
      cy.get('[role="dialog"]').within(() => {
        cy.get('input[name="name"]').type('ac');
        cy.contains('button', /^Add$/).click();
      });
      cy.wait('@add');
      cy.get('[data-testid="toast-error"]').should('contain', 'ac: This keyword is too short.');
    });
  });

  it('shows the insights and filters the threats from them', () => {
    cy.contains('[role="tab"]', 'Insights').click();
    cy.get('[data-testid="per-day-chart"] svg').should('exist');
    cy.get('[aria-label="Top issuers"]').should('contain', "Let's Encrypt");
    cy.get('button[aria-label="Show the confirmed threats"]').click();
    cy.location('hash').should('include', 'status=confirmed').and('not.include', 'tab=');
  });
});
