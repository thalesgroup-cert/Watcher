// Connectors page: smoke test + screenshots (--expose SHOT=<prefix> to name them, e.g. before / after), then the state lights
// (mocked).
const shot = (name) => cy.screenshot(`${Cypress.expose('SHOT') || 'run'}-${name}`, { capture: 'viewport', overwrite: true });

describe('Connectors', () => {
    beforeEach(() => {
        const { username, password } = Cypress.expose('testCredentials');
        cy.viewport(1440, 900);
        cy.visit('/#/login');
        cy.get('input[name="username"], input[type="text"]').first().type(username);
        cy.get('input[type="password"]').first().type(password, { log: false });
        cy.get('button[type="submit"]').first().click();
        cy.location('hash', { timeout: 15000 }).should('not.include', '/login');
    });

    it('lists connectors with KPI cards, filters and cards', () => {
        cy.visit('/#/connectors');
        cy.contains('Connectors', { timeout: 15000 }).should('be.visible');
        cy.contains('Configured').should('be.visible');
        cy.contains('button', /^(Edit|View)$/, { timeout: 15000 }).should('be.visible');
        shot('connectors');
    });

    it('opens a connector in the panel on the right, on its configuration, and keeps it in the address', () => {
        cy.visit('/#/connectors');
        cy.contains('button', 'Edit', { timeout: 15000 }).first().click();
        cy.get('#connector-drawer-title').should('be.visible');
        cy.get('.MuiDialog-root').should('not.exist');
        cy.location('hash').should('include', 'connector=').and('include', 'ctab=configuration');
        cy.get('[aria-label="Connector sections"]').within(() => {
          cy.contains('[role="tab"]', 'Configuration').should('have.attr', 'aria-selected', 'true');
          cy.contains('[role="tab"]', 'Configuration');
          cy.contains('[role="tab"]', 'Deliveries');
        });
        shot('connectors-edit');
    });

    it('tests a connector and shows the result on the card', () => {
        // The answer is held back a moment: a real test can end before the button is seen testing
        cy.intercept('POST', '/api/connectors/*/test/', { delay: 1500, statusCode: 200, body: { success: true, message: 'Connection OK' } }).as('testRun');
        cy.visit('/#/connectors');
        cy.contains('button', /^Test$/, { timeout: 15000 }).first().click();
        cy.contains(/Testing/).should('exist');
        shot('connectors-testing');
        cy.wait('@testRun');
        cy.contains('Connection OK').should('be.visible');
    });
});

// The AI connectors (3.8): one of them is the default AI, the others take over when it fails.
describe('Connectors - the default AI', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const ai = (id, name, isDefault) => ({ id, name, category: 'Artificial Intelligence', description: '', version: '1.0', status: 'configured', health: { status: 'healthy', checked_at: new Date().toISOString(), message: 'ok' }, readonly: false, is_default_llm: isDefault,
        author: 'Thales CERT', fields: [{ name: 'OPENAI_BASE_URL', label: 'OpenAI Base URL', type: 'text', settings_key: 'OPENAI_BASE_URL', placeholder: 'https://your-proxy.example.com/v1', value: 'https://api.openai.com/v1', overridden: false, from_default: true }] });
    const slack = { id: 'slack', name: 'Slack', category: 'Notifications', description: '', version: '1.0', status: 'configured', health: { status: 'healthy', checked_at: new Date().toISOString(), message: 'ok' }, readonly: false, fields: [] };
    let defaultId;

    beforeEach(() => {
        cy.on('uncaught:exception', () => false);
        defaultId = 'openai';
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: '', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', (req) => req.reply({ statusCode: 200, body: [slack, ai('openai', 'OpenAI', defaultId === 'openai'), ai('anthropic', 'Anthropic', defaultId === 'anthropic')] }));
        cy.intercept('POST', '/api/connectors/anthropic/set-default-llm/', (req) => {
            defaultId = req.body.is_default_llm ? 'anthropic' : null;
            req.reply({ statusCode: 200, body: ai('anthropic', 'Anthropic', !!req.body.is_default_llm) });
        }).as('setDefault');
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
    });

    describe('the card opens the connector', () => {
        const card = (id) => cy.get(`[data-testid="connector-card-${id}"]`, { timeout: 20000 });

        it('opens its Overview when the card is clicked anywhere, and has the pointer', () => {
            card('slack').should('have.css', 'cursor', 'pointer');
            card('slack').find('[class*="MuiTypography-h4"]').first().click();
            cy.get('#connector-drawer-title').should('be.visible');
            cy.location('hash').should('include', 'connector=slack').and('not.include', 'ctab=');
            cy.contains('[role="tab"]', 'Overview').should('have.attr', 'aria-selected', 'true');
        });

        it('opens its Configuration from the Edit button, and the card does not answer to that same click', () => {
            card('slack').contains('button', 'Edit').click();
            cy.location('hash').should('include', 'ctab=configuration');
            cy.contains('[role="tab"]', 'Configuration').should('have.attr', 'aria-selected', 'true');
        });

        it('stays closed for a click on Test or on the Default AI switch', () => {
            cy.intercept('POST', '/api/connectors/*/test/', { statusCode: 200, body: { success: true, message: 'Connected' } });
            card('slack').contains('button', 'Test').click();
            card('anthropic').find('input[aria-label="Use Anthropic as the default AI"]').click();
            cy.get('#connector-drawer-title').should('not.exist');
            cy.location('hash').should('not.include', 'connector=');
        });

        it('opens with Enter when the card has the focus', () => {
            card('slack').focus().type('{enter}');
            cy.get('#connector-drawer-title').should('be.visible');
            cy.location('hash').should('include', 'connector=slack');
        });
    });

    it('makes another AI the default one, and the first one loses the mark', () => {
        cy.get('input[aria-label="Use OpenAI as the default AI"]', { timeout: 20000 }).should('be.checked');
        cy.get('input[aria-label="Use Anthropic as the default AI"]').should('not.be.checked').click();
        cy.wait('@setDefault').its('request.body').should('deep.equal', { is_default_llm: true });
        cy.get('input[aria-label="Use Anthropic as the default AI"]').should('be.checked');
        cy.get('input[aria-label="Use OpenAI as the default AI"]').should('not.be.checked');
    });

    describe('usage and summary settings, on the Overview of an AI', () => {
        const USAGE = (days) => ({
            windowDays: days, calls: 42, failed: 2, promptTokens: 120000, completionTokens: 30000, cost: 0.37,
            perDay: Array.from({ length: days }, (_, i) => ({ date: new Date(Date.now() - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10), calls: i % 5, tokens: 1000, cost: 0.01 })),
        });
        beforeEach(() => {
            cy.intercept('GET', new RegExp('/api/connectors/openai/usage/'), (req) => req.reply({ statusCode: 200, body: USAGE(Number(new URL(req.url).searchParams.get('days') ?? 30)) })).as('usage');
            cy.intercept('GET', '/api/threats_watcher/summary/config/', { statusCode: 200, body: { regenerate_cooldown_minutes: 60 } });
            cy.intercept('PATCH', '/api/auth/profile', { statusCode: 200, body: { theme: '', preferences: {}, avatar_color: null, typewriter_enabled: false } }).as('patchProfile');
            cy.intercept('POST', '/api/threats_watcher/summary/config/', { statusCode: 200, body: { success: true, regenerate_cooldown_minutes: 15 } }).as('cooldown');
            cy.contains('[data-light]', 'OpenAI', { timeout: 20000 }).contains('button', 'Edit').click();
            cy.contains('[role="tab"]', 'Overview').click();
        });

        it('shows the calls, the tokens and the estimated cost, over the window chosen', () => {
            cy.get('[data-testid="ai-usage"]', { timeout: 20000 }).should('contain', '42').and('contain', '2 failed').and('contain', '120K').and('contain', '30K').and('contain', '$0.37');
            cy.get('[data-testid="ai-usage-chart"] svg').should('exist');
            cy.wait('@usage'); // the first display
            cy.contains('[data-testid="insights-window"] button', '7 days').click();
            cy.wait('@usage').its('request.url').should('include', 'days=7');
            cy.location('hash').should('include', 'idays=7');
        });

        it('keeps the typewriter effect of the summaries here, in the profile of the person', () => {
            cy.contains('label', 'Typewriter effect').find('input').should('be.checked').click();
            cy.wait('@patchProfile').its('request.body').should('deep.equal', { typewriter_enabled: false });
        });

        it('sets the waiting time between two regenerations of a summary', () => {
            // 60 minutes is the sixth step of the slider; a range input cannot be typed into, so it is set as the browser would
            cy.get('input[aria-label="Regeneration cooldown"]', { timeout: 20000 }).should('have.attr', 'aria-valuenow', '5').then(($input) => {
                const set = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                set.call($input[0], '3');
                $input[0].dispatchEvent(new Event('input', { bubbles: true }));
                $input[0].dispatchEvent(new Event('change', { bubbles: true }));
            });
            cy.wait('@cooldown').its('request.body').should('deep.equal', { regenerate_cooldown_minutes: 15 });
        });
    });

    it('says that a field still holds the default of the library, and shows its example while it is empty', () => {
        cy.contains('button', 'Edit', { timeout: 20000 }).first().click();
        cy.contains('[role="tab"]', 'Configuration').click();
        cy.contains('LiteLLM default').should('be.visible');
        cy.get('input[placeholder="https://your-proxy.example.com/v1"]').should('exist');
    });

    it('groups the connectors by category, the categories and the connectors by name', () => {
        cy.contains('Artificial Intelligence', { timeout: 20000 }).should('be.visible');
        cy.get('.MuiCard-root h4, .MuiCard-root [class*="MuiTypography-h4"]').then(($names) => {
          expect([...$names].map((n) => n.textContent)).to.deep.equal(['Anthropic', 'OpenAI', 'Slack']);
        });
        cy.contains('button', 'Group by category').should('have.attr', 'aria-pressed', 'true');
        // Ungrouped, they are still by name
        cy.contains('button', 'Group by category').click();
        cy.get('.MuiCard-root [class*="MuiTypography-h4"]').then(($names) => {
          expect([...$names].map((n) => n.textContent)).to.deep.equal(['Anthropic', 'OpenAI', 'Slack']);
        });
      });

    it('tells what a connector is and what it reads, on its Overview tab', () => {
        cy.contains('button', 'Edit', { timeout: 20000 }).first().click();
        cy.contains('[role="tab"]', 'Overview').click();
        cy.location('hash').should('not.include', 'ctab=');
        cy.contains('Thales CERT').scrollIntoView().should('be.visible');
        cy.get('[data-testid="connector-settings"]').within(() => {
          cy.contains('OPENAI_BASE_URL');
          cy.contains('LiteLLM default');
          cy.contains('https://your-proxy.example.com/v1');
        });
      });

    it('lists what the connector did on its Deliveries tab, and filters it', () => {
        const DELIVERIES = [
          { id: 2, kind: 'ai', ok: false, message: 'AuthenticationError: invalid x-api-key', subject: 'anthropic/claude-haiku-5-5', duration: 0.4, created_at: new Date(Date.now() - 600000).toISOString() },
          { id: 1, kind: 'test', ok: true, message: 'Connection OK', subject: '', duration: 1.2, created_at: new Date(Date.now() - 3600000).toISOString() },
        ];
        cy.intercept({ method: 'GET', pathname: '/api/connectors/anthropic/deliveries/' }, (req) => {
          req.reply({ statusCode: 200, body: req.query.kind ? DELIVERIES.filter((d) => d.kind === req.query.kind) : DELIVERIES });
        }).as('deliveries');
        cy.contains('button', 'Edit', { timeout: 20000 }).first().click();
        cy.contains('[role="tab"]', 'Deliveries').click();
        cy.get('[data-testid="delivery-row"]').should('have.length', 2);
        cy.get('[data-testid="delivery-row"]').first().should('contain', 'AI call').and('contain', 'Failed').and('contain', 'invalid x-api-key');
        cy.contains('button', 'Tests').click();
        cy.get('@deliveries.all').should((calls) => expect(calls.at(-1).request.url).to.include('kind=test'));
        cy.get('[data-testid="delivery-row"]').should('have.length', 1).and('contain', 'Connection OK');
      });

    it('says so when a connector has done nothing yet', () => {
        cy.intercept({ method: 'GET', pathname: '/api/connectors/anthropic/deliveries/' }, { statusCode: 200, body: [] });
        cy.contains('button', 'Edit', { timeout: 20000 }).first().click();
        cy.contains('[role="tab"]', 'Deliveries').click();
        cy.get('[data-testid="deliveries-empty"]').should('be.visible');
      });
});

describe('Connectors - the state lights', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();
    const connector = (id, name, status, health) => ({ id, name, category: 'Notifications', description: '', version: '1.0', status, health, readonly: false, fields: [] });
    const CONNECTORS = [
        connector('slack', 'Slack', 'configured', { status: 'healthy', checked_at: ago(5), message: 'Connected' }),
        connector('misp', 'MISP', 'configured', { status: 'healthy', checked_at: ago(8), message: 'Connected' }),
        connector('thehive', 'TheHive', 'configured', { status: 'unhealthy', checked_at: ago(15), message: 'Connection refused' }),
        connector('smtp', 'SMTP', 'partial', null),
        connector('citadel', 'Citadel', 'configured', { status: 'unknown', checked_at: null, message: null }),
        connector('ldap', 'LDAP', 'disabled', null),
    ];

    beforeEach(() => {
        cy.viewport(1440, 900);
        cy.on('uncaught:exception', () => false);
        cy.intercept('GET', '/api/**', { statusCode: 200, body: { results: [], next: null, previous: null } });
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: 'darkly', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', { statusCode: 200, body: CONNECTORS });
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
        cy.get('[data-testid="light-ok"]', { timeout: 20000 }).should('be.visible');
    });

    it('counts the connectors by light, and says what each light means', () => {
        cy.get('[data-testid="light-ok"]').should('contain', 'Working').and('contain', '2').and('contain', 'The last test passed.');
        cy.get('[data-testid="light-problem"]').should('contain', 'Problem').and('contain', '1').and('contain', 'open the connector to see why');
        cy.get('[data-testid="light-unfinished"]').should('contain', 'To finish').and('contain', '1');
        cy.get('[data-testid="light-untested"]').should('contain', 'Not tested').and('contain', '1').and('contain', 'press Test');
        cy.get('[data-testid="light-off"]').should('contain', 'Not set up').and('contain', '1');
    });

    it('shows one light on each card, with when it was checked', () => {
        cy.get('[data-light="ok"]').filter('.MuiCard-root').should('have.length', 2);
        cy.get('.MuiCard-root[data-light="problem"]').should('contain', 'TheHive').and('contain', 'Problem').invoke('text').should('match', /Checked 1[4-7] minutes ago/); // the spec was loaded a little before this test runs
        cy.get('.MuiCard-root[data-light="unfinished"]').should('contain', 'SMTP').and('contain', 'To finish');
        cy.get('.MuiCard-root[data-light="untested"]').should('contain', 'Citadel').and('contain', 'Never tested');
        cy.get('.MuiCard-root[data-light="off"]').should('contain', 'LDAP').and('contain', 'Not set up').and('not.contain', 'Never tested');
    });

    it('shows the reason of a problem when hovering its light', () => {
        cy.get('.MuiCard-root[data-light="problem"] [data-testid="connector-light"]').trigger('mouseover');
        cy.contains('Connection refused').should('be.visible');
    });

    it('lists only the connectors of a light when its card is clicked, and all of them when it is clicked again', () => {
        cy.get('[data-testid="light-problem"] button').click();
        cy.get('.MuiCard-root[data-light]').should('have.length', 1).first().should('contain', 'TheHive');
        cy.get('[data-testid="light-problem"] button').should('have.attr', 'aria-pressed', 'true').click();
        cy.get('.MuiCard-root[data-light]').should('have.length', 6);
    });
});

describe('Connectors - scheduled jobs', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();
    const inMinutes = (minutes) => new Date(Date.now() + minutes * 60_000).toISOString();
    const recent = (durations, failedLast = false) =>
        durations.map((duration, i) => ({ started_at: ago((durations.length - i) * 30), duration, failed: failedLast && i === durations.length - 1 }));
    const JOBS = [
        {
            key: 'threats_watcher.main_watch', module: 'Threats Watcher', label: 'Main watch (RSS feeds, words, keywords)', schedule: 'every 30 minutes',
            next_run: inMinutes(12), running: false, running_since: null, reported: true, tracked: true,
            last: { started_at: ago(18), finished_at: ago(3), duration: 426, failed: false, error: '', counts: { feeds: 217, keyword_matches: 12 } },
            average_duration: 380, recent: recent([300, 350, 420, 426]),
        },
        {
            key: 'data_leak.main_data_leak', module: 'Data Leak', label: 'Fetch searx & pastebin', schedule: 'every 5 minutes',
            next_run: inMinutes(2), running: true, running_since: ago(4), reported: true, tracked: true,
            last: { started_at: ago(9), finished_at: ago(2), duration: 426, failed: false, error: '', counts: { keywords: 422, pastebin_unavailable: 1, overran: 1 } },
            average_duration: 300, recent: recent([280, 290, 426]),
        },
        {
            key: 'cyber_watch.fetch_latest_cves', module: 'Cyber Watch', label: 'Fetch latest CVEs', schedule: 'every 30 minutes',
            next_run: inMinutes(20), running: false, running_since: null, reported: true, tracked: true,
            last: { started_at: ago(40), finished_at: ago(39), duration: 3, failed: true, error: 'ConnectionError: cve.circl.lu unreachable', counts: {} },
            average_duration: 4, recent: recent([4, 5, 3], true),
        },
        {
            key: 'threats_watcher.cleanup', module: 'Threats Watcher', label: 'Cleanup', schedule: 'every day at 08:00',
            next_run: inMinutes(60 * 20), running: false, running_since: null, reported: false, tracked: false, last: null, average_duration: null, recent: [],
        },
    ];

    beforeEach(() => {
        cy.viewport(1440, 900);
        cy.on('uncaught:exception', () => false);
        cy.intercept('GET', '/api/**', { statusCode: 200, body: { results: [], next: null, previous: null } });
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: 'darkly', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', { statusCode: 200, body: [] });
        cy.intercept('GET', '/api/common/scheduled_jobs/', { statusCode: 200, body: { jobs: JOBS } }).as('jobs');
        cy.visit('/#/connectors?tab=jobs', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
        cy.get('[data-testid="job-row"]', { timeout: 20000 }).should('have.length', 4);
    });

    it('is a tab of the connectors, kept in the URL', () => {
        cy.contains('[role="tab"]', 'Scheduled jobs').should('have.attr', 'aria-selected', 'true');
        cy.location('hash').should('include', 'tab=jobs');
    });

    it('counts the jobs that are running, failed or overran', () => {
        cy.get('[data-testid="jobs-summary"]').should('contain', '4 scheduled jobs').and('contain', '1 running').and('contain', '1 failed on the last pass').and('contain', '1 overran');
    });

    it('says when each job ran, how long it took, what it did and when it runs next', () => {
        cy.get('[data-key="threats_watcher.main_watch"]').within(() => {
            cy.contains('Main watch (RSS feeds, words, keywords)');
            cy.contains('Threats Watcher');
            cy.contains('every 30 minutes');
            cy.contains('7 min 6 s');
            cy.contains('average 6 min 20 s');
            cy.contains('feeds 217 - keyword matches 12');
            cy.contains(/in 1[0-2] minutes/);
            cy.get('[data-testid="job-trend"]').should('exist');
            cy.get('[data-testid="job-running"]').should('not.exist');
        });
    });

    it('flags a job that is running, one that failed and one that overran its cycle', () => {
        cy.get('[data-key="data_leak.main_data_leak"]').within(() => {
            cy.get('[data-testid="job-running"]').should('contain', 'Running');
            cy.get('[data-testid="job-overran"]').should('contain', 'Overran its cycle');
            cy.contains('Since');
            cy.contains('keywords 422 - pastebin unavailable 1 - overran 1');
        });
        cy.get('[data-key="cyber_watch.fetch_latest_cves"]').within(() => {
            cy.get('[data-testid="job-failed"]').should('contain', 'Failed');
        });
    });

    it('tells a job that has not run yet from one that keeps no summary', () => {
        cy.intercept('GET', '/api/common/scheduled_jobs/', {
            statusCode: 200,
            body: { jobs: [{ ...JOBS[0], key: 'x.new', label: 'A new job', reported: false, last: null, average_duration: null, recent: [] }, JOBS[3]] },
        });
        cy.reload();
        cy.get('[data-key="x.new"]').should('contain', 'No pass yet');
        cy.get('[data-key="threats_watcher.cleanup"]').should('contain', 'No summary kept');
    });

    it('says when a job keeps no summary', () => {
        cy.get('[data-key="threats_watcher.cleanup"]').should('contain', 'No summary kept').and('contain', 'every day at 08:00');
    });
});

describe('Connectors - every connector on one page', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const connectors = (count) =>
        Array.from({ length: count }, (_, i) => ({
            id: `connector_${i}`, name: `Connector ${String(i + 1).padStart(2, '0')}`, category: 'Notifications', description: '', version: '1.0',
            status: 'configured', health: null, readonly: false, fields: [],
        }));

    const open = (count) => {
        cy.viewport(1440, 900);
        cy.on('uncaught:exception', () => false);
        cy.intercept('GET', '/api/**', { statusCode: 200, body: { results: [], next: null, previous: null } });
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: 'darkly', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', { statusCode: 200, body: connectors(count) });
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
        cy.contains('Showing', { timeout: 20000 });
    };

    it('shows the sixteen connectors of an instance together, with no page to turn', () => {
        open(16);
        cy.contains('Showing 1 to 16 of 16 entries').should('be.visible');
        cy.get('[data-testid="connector-light"]').should('have.length', 16);
        cy.get('.MuiPagination-root').should('not.exist');
    });

    it('only turns pages when there are more than twenty-five', () => {
        open(30);
        cy.contains('Showing 1 to 25 of 30 entries').should('be.visible');
        cy.get('[data-testid="connector-light"]').should('have.length', 25);
        cy.get('.MuiPagination-root').contains('button', '2').click();
        cy.contains('Showing 26 to 30 of 30 entries').should('be.visible');
        cy.get('[data-testid="connector-light"]').should('have.length', 5);
    });
});

// Pause: the settings stay, nothing goes through the connector until it is resumed.
describe('Connectors - pause', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const slack = (paused) => ({
        id: 'slack', name: 'Slack', category: 'Notifications', description: '', version: '1.0', status: 'configured', paused,
        health: { status: 'healthy', checked_at: new Date().toISOString(), message: '' }, author: 'Thales CERT',
        fields: [{ name: 'SLACK_CHANNEL', label: 'Channel ID', type: 'text', value: 'C123', settings_key: 'SLACK_CHANNEL', overridden: false }],
    });
    let paused;

    beforeEach(() => {
        cy.on('uncaught:exception', () => false);
        paused = false;
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: '', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', (req) => req.reply({ statusCode: 200, body: [slack(paused)] }));
        cy.intercept('POST', '/api/connectors/slack/pause/', (req) => {
            paused = req.body.paused;
            req.reply({ statusCode: 200, body: slack(paused) });
        }).as('pause');
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
    });

    it('pauses a connector, shows it paused, then resumes it', () => {
        cy.contains('button', 'Edit', { timeout: 20000 }).first().click();
        cy.contains('[role="tab"]', 'Overview').click();
        cy.get('[data-testid="pause-connector"]').should('contain', 'Pause').click();
        cy.wait('@pause').its('request.body').should('deep.equal', { paused: true });
        cy.get('[data-testid="pause-connector"]').should('contain', 'Resume');
        cy.contains('button', /^Test$/).should('be.disabled');
        cy.get('[data-testid="light-paused"]').should('contain', '1');
        cy.get('[data-testid="pause-connector"]').click();
        cy.wait('@pause').its('request.body').should('deep.equal', { paused: false });
        cy.get('[data-testid="pause-connector"]').should('contain', 'Pause');
        cy.contains('button', /^Test$/).should('not.be.disabled');
    });
});

// The AI fallback order: the default AI, then the ranked AIs one after the other, then the local AI (mocked).
describe('Connectors - the AI fallback order', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const NAMES = { openai: 'OpenAI', anthropic: 'Anthropic', gemini: 'Gemini', ollama: 'Ollama', local_llm: 'Local AI' };
    const ai = (id, extra = {}) => ({ id, name: NAMES[id], category: 'Artificial Intelligence', description: '', version: '1.0', status: 'configured', health: { status: 'healthy', checked_at: new Date().toISOString(), message: 'ok' },
        readonly: false, is_default_llm: id === defaultId, llm_fallback_order: null, paused: false, author: 'Thales CERT', fields: [], ...extra });
    let order;
    let defaultId;
    let defaultExtra;
    const rank = (id) => (order.includes(id) ? order.indexOf(id) + 1 : null);
    const connectors = () => [
        ai('anthropic', { llm_fallback_order: rank('anthropic') }),
        ai('gemini', { llm_fallback_order: rank('gemini') }),
        ai('local_llm'),
        ai('ollama', { status: 'partial', llm_fallback_order: rank('ollama') }),
        ai('openai', { llm_fallback_order: rank('openai'), ...defaultExtra }),
    ];
    const panel = () => cy.get('[data-testid="ai-fallback-order"]', { timeout: 20000 });
    const steps = () => panel().find('ol > li');

    beforeEach(() => {
        cy.on('uncaught:exception', () => false);
        order = ['anthropic'];
        defaultId = 'openai';
        defaultExtra = {},
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: '', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', (req) => req.reply({ statusCode: 200, body: connectors() }));
        cy.intercept('POST', '/api/connectors/llm-fallback-order/', (req) => {
            order = req.body.order;
            req.reply({ statusCode: 200, body: connectors() });
        }).as('saveOrder');
        cy.intercept('POST', '/api/connectors/*/set-default-llm/', (req) => {
            const id = req.url.split('/').slice(-3)[0];
            order = [defaultId, ...order.filter((c) => c !== id && c !== defaultId)];
            defaultId = id;
            req.reply({ statusCode: 200, body: connectors().find((c) => c.id === id) });
        }).as('setDefault');
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
    });

    it('shows the default AI first, the ranked ones, and the local AI last', () => {
        steps().should('have.length', 3);
        steps().eq(0).should('contain', 'OpenAI').and('contain', 'default AI');
        steps().eq(1).should('contain', 'Anthropic');
        steps().eq(2).should('contain', 'Local AI').and('contain', 'always last');
        cy.get('[data-testid="fallback-ai-badge"]').should('have.length', 1).and('contain', 'Fallback #1');
    });

        it('offers no way to add or remove an AI by hand', () => {
        steps().should('have.length', 3);
        panel().find('[role="combobox"]').should('not.exist');
        panel().find('button[aria-label^="Remove"]').should('not.exist');
        panel().should('not.contain', 'Add as fallback');
    });

    it('moves an AI up, each change saving the whole order', () => {
        order = ['anthropic', 'gemini'];
        cy.reload();
        cy.get('button[aria-label="Move Gemini up"]', { timeout: 20000 }).click();
        cy.wait('@saveOrder').its('request.body').should('deep.equal', { order: ['gemini', 'anthropic'] });
        steps().eq(1).should('contain', 'Gemini');
        steps().eq(2).should('contain', 'Anthropic');
        cy.get('button[aria-label="Move Anthropic down"]').should('not.be.visible');
    });

    it('moves rank 1 up to the default AI, the former default AI taking rank 1', () => {
        order = ['anthropic', 'gemini'];
        cy.reload();
        cy.get('button[aria-label="Make Anthropic the default AI"]', { timeout: 20000 }).click();
        cy.wait('@setDefault').its('request.body').should('deep.equal', { is_default_llm: true });
        steps().eq(0).should('contain', 'Anthropic').and('contain', 'default AI');
        steps().eq(1).should('contain', 'OpenAI');
        steps().eq(2).should('contain', 'Gemini');
    });

    it('moves the default AI down to rank 1 the same way', () => {
        cy.get('button[aria-label="Swap OpenAI with Anthropic"]', { timeout: 20000 }).click();
        cy.wait('@setDefault').its('request.url').should('contain', '/api/connectors/anthropic/set-default-llm/');
        steps().eq(0).should('contain', 'Anthropic');
        steps().eq(1).should('contain', 'OpenAI');
    });

    it('says how an AI joins the list when none is ranked', () => {
        order = [];
        cy.reload();
        panel().should('contain', 'an AI is added here once its test succeeds');
    });

    it('marks the default AI as skipped when it is not configured', () => {
        defaultExtra = { status: 'partial' };
        cy.reload();
        steps().eq(0).should('contain', 'OpenAI').and('contain', 'Not configured: skipped');
    });

    it('sits in the Artificial Intelligence section and shows the logo of each AI next to its name', () => {
        panel().parent().parent().should('contain', 'Artificial Intelligence');
        steps().eq(0).find('img').should('have.attr', 'src').and('contain', '/connectors/openai.png');
        steps().eq(1).find('img').should('have.attr', 'src').and('contain', '/connectors/anthropic.png');
        steps().eq(2).find('img').should('have.attr', 'src').and('contain', '/connectors/local_llm.png');
    });

    it('folds and unfolds, with the chain on one line when folded', () => {
        cy.get('[data-testid="ai-fallback-order-toggle"]', { timeout: 20000 }).should('have.attr', 'aria-expanded', 'true').click();
        steps().should('not.be.visible');
        panel().should('contain', 'OpenAI → Anthropic → Local AI');
        cy.get('[data-testid="ai-fallback-order-toggle"]').should('have.attr', 'aria-expanded', 'false').click();
        steps().should('be.visible');
    });

    it('marks a ranked AI that is not configured as skipped', () => {
        order = ['ollama', 'anthropic'];
        cy.reload();
        steps().eq(1).should('contain', 'Ollama').and('contain', 'Not configured: skipped');
        steps().eq(2).should('contain', 'Anthropic').and('not.contain', 'skipped');
    });
});

// A secret typed in is shown as it is: asking the server would bring back the stored one, empty at the first setup
describe('Connectors - a secret typed in', () => {
    const USER = { id: 1, username: 'admin', first_name: 'Ada', last_name: 'Admin', email: '', is_superuser: true, is_staff: true, groups: [], permissions: [] };
    const openai = { id: 'openai', name: 'OpenAI', category: 'Artificial Intelligence', description: '', version: '1.0', status: 'disabled', health: { status: 'unknown', checked_at: null, message: '' },
        readonly: false, is_default_llm: false, llm_fallback_order: null, paused: false, author: 'Thales CERT',
        fields: [{ name: 'OPENAI_API_KEY', label: 'OpenAI API Key', type: 'password', settings_key: 'OPENAI_API_KEY', sensitive: true, value: '', overridden: false, from_default: false }] };

    beforeEach(() => {
        cy.on('uncaught:exception', () => false);
        cy.intercept('GET', '/api/auth/user', { statusCode: 200, body: USER });
        cy.intercept('GET', '/api/auth/profile', { statusCode: 200, body: { theme: '', preferences: {}, avatar_color: null } });
        cy.intercept('GET', '/api/connectors/', { statusCode: 200, body: [openai] });
        cy.intercept({ method: 'GET', pathname: '/api/connectors/openai/', query: { reveal: 'true' } }, { statusCode: 200, body: openai }).as('reveal');
        cy.visit('/#/connectors', { onBeforeLoad: (win) => win.document.cookie = 'session_active=1' });
        cy.contains('[data-light]', 'OpenAI', { timeout: 20000 }).contains('button', 'Edit').click();
        cy.contains('[role="tab"]', 'Configuration').click();
    });

    it('shows the key typed in without reading the stored one, and hides it again', () => {
        cy.get('#field-OPENAI_API_KEY').type('sk-typed-key').should('have.attr', 'type', 'password');
        cy.get('button[aria-label="Show value"]').click();
        cy.get('#field-OPENAI_API_KEY').should('have.attr', 'type', 'text').and('have.value', 'sk-typed-key');
        cy.get('@reveal.all').should('have.length', 0);
        cy.get('button[aria-label="Hide value"]').click();
        cy.get('#field-OPENAI_API_KEY').should('have.attr', 'type', 'password').and('have.value', 'sk-typed-key');
    });
});