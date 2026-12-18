<p align="center">
    <img alt="Watcher Logo" src="/Watcher/static/watcher-logo-resize.png" height="200" width="200">
</p>

<p align="center">
    <strong>Open source cyber threat watch for security teams: what is trending, what is exploited, who is copying your brand, what has leaked.</strong>
</p>

<p align="center">
    <a href="https://thalesgroup-cert.github.io/Watcher/guide/install-watcher/launch-watcher/">
        <img src="https://img.shields.io/badge/Install-Guide-informational?style=for-the-badge&logo=docker" alt="Install">
    </a>
    <a href="https://thalesgroup-cert.github.io/Watcher/">
        <img src="https://img.shields.io/badge/Documentation-Read-informational?style=for-the-badge&logo=readthedocs" alt="Documentation">
    </a>
    <a href="https://github.com/thalesgroup-cert/Watcher/releases">
        <img src="https://img.shields.io/github/v/release/thalesgroup-cert/Watcher?style=for-the-badge&logo=github" alt="Latest release">
    </a>
    <a href="https://github.com/thalesgroup-cert/Watcher">
        <img src="https://img.shields.io/github/stars/thalesgroup-cert/Watcher?style=for-the-badge&logo=github" alt="Stars">
    </a>
    <a href="./LICENSE">
        <img src="https://img.shields.io/github/license/thalesgroup-cert/Watcher?style=for-the-badge&logo=opensourceinitiative&logoColor=white" alt="License">
    </a>
</p>

<p align="center">
    <a href="https://trendshift.io/repositories/15680?utm_source=repository-badge&utm_medium=badge&utm_campaign=badge-repository-15680" target="_blank" rel="noopener noreferrer">
        <img src="https://trendshift.io/api/badge/repositories/15680" alt="thalesgroup-cert/Watcher | Trendshift" width="250" height="55"/>
    </a>
    <a href="https://trendshift.io/repositories/15680?utm_source=trendshift-badge&utm_medium=badge&utm_campaign=badge-trendshift-15680" target="_blank" rel="noopener noreferrer">
        <img src="https://trendshift.io/api/badge/trendshift/repositories/15680/daily?language=JavaScript" alt="thalesgroup-cert/Watcher | Trendshift" width="250" height="55"/>
    </a>
</p>

Watcher is a self-hosted platform, built by the [Thales Group CERT](https://github.com/thalesgroup-cert), that keeps an eye on the threats aimed at your organisation, every day and without you looking: news and vulnerabilities, look-alike domains, leaked data and hostile websites. It writes the briefing with the AI of your choice and hands what matters to the tools you already use.

<p align="center">
    <img alt="A tour of Watcher" src="/Watcher/static/watcher-demo.gif" width="90%">
</p>
<p align="center"><em>A tour of Watcher, with fictional data.</em></p>

## What it does

### Know what is trending, and what it means for you
Watcher reads hundreds of CERT and security feeds every 30 minutes and shows the words that jump. An AI writes the weekly report and the breaking news, clustered by severity, with the sites it relies on.

<p align="center">
    <img alt="Threats Watcher" src="/Watcher/static/threats-watcher.gif" width="85%">
</p>

### See which vulnerabilities are really dangerous
New CVEs are flagged when they are exploited in the wild (CISA catalogue) and scored by EPSS. Ransomware victims and groups are followed too. Watch rules alert you when something matches your own products, vendors or sector.

<p align="center">
    <img alt="Cyber Watch" src="/Watcher/static/cyber-watch.gif" width="85%">
</p>

### Catch look-alike domains and takeover risks
Typosquatted domains (dnstwist), certificates issued for your keywords (Certificate Transparency in real time) and your subdomains pointing to a service nobody owns anymore, all triaged in one list.

<p align="center">
    <img alt="DNS threats: look-alike domains, certificates and subdomain takeover risks" src="/Watcher/static/suspicious-domain-names-detection.gif" width="85%">
</p>

### Find your data before someone else uses it
Your domains, internal names and key formats are searched on paste sites, code hosts and forums. Each finding comes with a screenshot of the page, since leaked pages are often deleted afterwards.

<p align="center">
    <img alt="Data leak alerts found on paste sites and code hosts" src="/Watcher/static/data-leak-detection.gif" width="85%">
</p>

### Keep watching hostile websites
Malicious domains are followed for changes of hosting, mail servers, content and expiry. Precise web pages are versioned: the change is shown as a diff, with a screenshot of each version.

<p align="center">
    <img alt="Website monitoring" src="/Watcher/static/suspicious-domain-names-monitoring.gif" width="85%">
</p>

## Quick start

To try Watcher on your machine, you need Docker with Compose v2. The secret keys to set, and the settings behind a proxy, are in the [quick trial](https://thalesgroup-cert.github.io/Watcher/guide/install-watcher/launch-watcher/#quick-trial-on-your-machine) of the guide. From the repository root:

```bash
git clone https://github.com/thalesgroup-cert/Watcher.git
cd Watcher
cp .env.example .env          # then set the two secret keys and the DB_* passwords in it (see the Installation Guide)
docker compose pull           # the latest published images
docker compose up -d          # no build

docker compose exec watcher python manage.py migrate
docker compose exec watcher python manage.py createsuperuser
docker compose exec watcher python manage.py populate_db   # optional: sources and banned words to start with
```

Open **http://localhost:9002** and sign in. This quick trial is for your own machine only: it serves Watcher in HTTP on every network interface. On a server, with TLS and a domain name, follow the [Installation Guide](https://thalesgroup-cert.github.io/Watcher/guide/install-watcher/launch-watcher/#install) (the `deployment/` folder, with `make`).

## Platform Architecture

```mermaid
flowchart LR
    subgraph SRC["External sources"]
        RSS["RSS / CERT advisories"]
        CVE["CVE, CISA KEV, EPSS & ransomware feeds"]
        CT["Certificate Transparency"]
        WEB["Paste sites & code registries"]
        RSS ~~~ CVE ~~~ CT ~~~ WEB
    end

    subgraph HOST["Host server (Docker)"]
        TRAEFIK["Traefik<br/>TLS reverse proxy"]
        subgraph WATCHER["Watcher (Django)"]
            UI["React UI / Django admin"]
            API["Django REST API"]
            JOBS["Scheduled jobs (APScheduler)<br/>Threats · CyberWatch · DNS Threats<br/>Data Leak · Website Monitoring"]
            LLM["AI gateway (LiteLLM)"]
            CONN["Connectors"]
        end
        CERTSTREAM["CertStream"]
        SEARX["SearXNG"]
        SHOTS["Screenshotter<br/>isolated headless browser"]
        DB[("MySQL")]
    end

    AI["AI providers<br/>OpenAI · Anthropic · Gemini · Ollama"]

    subgraph OUT["Outputs"]
        HIVE["TheHive"]
        MISP["MISP"]
        CHAT["Slack / Citadel"]
        MAIL["Email (SMTP)"]
    end

    ANALYST(["Analyst"]) --> TRAEFIK --> UI
    UI <--> API
    API <--> DB
    JOBS <--> DB
    RSS & CVE --> JOBS
    CT --> CERTSTREAM --> JOBS
    WEB --> SEARX --> JOBS
    JOBS --> SHOTS
    JOBS --> LLM --> AI
    JOBS --> CONN
    API --> CONN
    CONN --> HIVE & MISP & CHAT & MAIL
```

Watcher's modular architecture ensures scalability, reliability, and easy integration with your existing security stack. Everything runs in one Django process, scheduler included: no Celery, no Redis.

## Works with your tools

- **AI**: OpenAI, Anthropic, Gemini, Ollama or any OpenAI-compatible endpoint, with a default and a fallback order; a small local model answers when none does.
- **TheHive**: creates alerts for what Watcher detects and adds observables and comments to an existing alert instead of opening a duplicate.
- **Cortex**: the [`Watcher_Check` analyzer](https://github.com/TheHive-Project/Cortex-Analyzers/tree/master/analyzers/Watcher) and the [`Watcher_Add`, `Watcher_Remove`, `Watcher_Transfer` and `Watcher_Update` responders](https://github.com/TheHive-Project/Cortex-Analyzers/tree/master/responders/Watcher) are published in the TheHive-Project/Cortex-Analyzers repository.
- **MISP**: exports indicators to MISP from the threat you open.
- **Slack, Citadel and e-mail**: every notification is switched on, channel by channel, by an administrator.
- **Sign-in**: local accounts, LDAP or single sign-on with any OpenID Connect provider.
- **Open data**: CIRCL CVE, CISA KEV, FIRST EPSS, ransomware.live, ransomlook.io, RDAP, CertStream.

Settings, credentials and health of each connector live in one **Connectors** page, with a test button.

## Learn more

[Documentation](https://thalesgroup-cert.github.io/Watcher/) - [Installation Guide](https://thalesgroup-cert.github.io/Watcher/guide/install-watcher/launch-watcher/) - [Contributing](CONTRIBUTING.md) - [Security policy](SECURITY.md)

Contributions are welcome: please read the [Contributing Guide](CONTRIBUTING.md), then open an [issue](https://github.com/thalesgroup-cert/Watcher/issues/new/choose) or a pull request (to the `test` branch). Security vulnerabilities go through [GitHub Security Advisories](https://github.com/thalesgroup-cert/Watcher/security/advisories/new), not a public issue.
