# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.6.0] - 2026-12-19

### Added

- A refresh button on each subscription device that polls NeN again immediately.
- Power peak sensors (current and previous month) and attributes for the quality of the data: missing/partial/estimated counts, distributor and robo figures, meter readings per tariff band, and the real/estimated split of the previous month.

### Fixed

- Previous-month consumption was always unset: `pastMonths[].period` comes as "Nov, 2026" and the daily series only covers the current month. Both formats are read now, and a partial month is never summed.

## [1.5.0] - 2026-12-19

### Added

- An effective unit cost sensor for electricity and gas: the monthly rate divided by the previous month's consumption.

## [1.4.0] - 2026-12-19

### Added

- Italian and English translations for the sensor and device names, through Home Assistant's entity and device translation keys.
- A previous-month consumption sensor for electricity and gas, computed from NeN's monthly aggregate or the daily series.

### Changed

- The "Consumption YTD" sensors are now labelled "Monthly Consumption": the API value resets at the start of each month.

## [1.3.0] - 2026-12-18

### Changed

- HTTP requests now carry an explicit timeout (30 s total, 10 s connect) and transient failures (429, 5xx, network errors) are retried with exponential backoff and jitter instead of failing immediately.
- The ID token is refreshed from its own `exp` claim, five minutes before expiry, instead of a fixed 55-minute assumption; concurrent requests share a single Cognito login.
- The Cognito pool and client ids are read at runtime from the site's page config, falling back to the values in `const.py` when the site cannot be read.
- Login falls back to the site's own `CUSTOM_AUTH` flow when Cognito reports `USER_SRP_AUTH` as unavailable.
- Requests send a browser User-Agent instead of aiohttp's default.
- The coordinator warns when `/profile/details` lists a home context that `/profile/home-contexts` omits, so a closed supply's final bill cannot be missed silently.

### Removed

- The `/invoices` call. Its result was never read by anything, so it cost one request per refresh and produced nothing. The endpoint stays documented in `docs/API.md`.

## [1.2.0] - 2026-08-08

### Added

- Reauthentication. When NeN rejects the stored password, Home Assistant now prompts for a new one instead of failing silently every six hours. The existing config entry is updated in place, so entity IDs and recorded history survive; previously the only remedy was deleting and re-adding the integration, which lost both.
- Monthly Rate exposes `contract_activation_date`, from the contract's activation date.

### Fixed

- A network failure or an AWS outage during login was reported as an authentication error. Only a credential rejection from Cognito counts as one now; anything else is treated as transient and retried, so a passing outage cannot prompt for a password that is still correct.

## [1.1.0] - 2026-08-08

### Added

- An options flow to choose which contracts to set up, from the integration's **Configure** menu. Deselecting a contract removes its devices and entities; contracts added to the account later are set up automatically.
- Monthly Rate exposes `rate_before_discount`, `discount` and `cost_breakdown` attributes, the last splitting the rate into the categories NeN itself uses.
- `docs/API.md`, documenting the endpoints the integration calls.

### Fixed

- Monthly Rate ignored `subscriptionDiscount`, so accounts with a discount saw a higher rate than the NeN app shows. The sensor now reports the rate net of the discount. Accounts without a discount are unaffected.

### Internal

- `coordinator.py` brought under test, from no coverage to 94%.
- The CI type check now runs against the real dependencies. Without them installed, `ignore_missing_imports` was hiding every error that depended on aiohttp's or Home Assistant's types, including two genuine ones in `api.py`.

## [1.0.0] - 2026-08-08

First tagged release. Everything below is what the integration ships with, not a diff against an earlier version.

### Added

- Config flow for setup through the UI with a NeN account email and password, authenticating against Cognito.
- A separate device per contract/POD, so accounts with more than one property are represented distinctly.
- Electricity sensors: consumption year-to-date, annual cap, annual cap usage percentage, last day consumption.
- Gas sensors: consumption year-to-date, last month consumption.
- Sensors for both utilities: monthly rate, commodity unit price, last bill date, last bill charge date, last bill payment status.
- English and Italian translations for the config flow.
- Device deletion for contracts the account no longer reports, so closed contracts can be removed from the UI.

### Notes

- Data is polled every 6 hours. NeN publishes no official API, so endpoints may change without notice.
- These sensors expose account-level totals and are not suitable as primary sources for the Home Assistant Energy Dashboard. See the README for details.
- Requires Home Assistant 2026.4.4 or later, enforced through `hacs.json`.

[1.6.0]: https://github.com/matteolomba/nen-hacs-component/releases/tag/v1.6.0
[1.5.0]: https://github.com/matteolomba/nen-hacs-component/releases/tag/v1.5.0
[1.4.0]: https://github.com/matteolomba/nen-hacs-component/releases/tag/v1.4.0
[1.3.0]: https://github.com/matteolomba/nen-hacs-component/releases/tag/v1.3.0
[1.2.0]: https://github.com/abonforti/nen-hacs-component/releases/tag/v1.2.0
[1.1.0]: https://github.com/abonforti/nen-hacs-component/releases/tag/v1.1.0
[1.0.0]: https://github.com/abonforti/nen-hacs-component/releases/tag/v1.0.0
