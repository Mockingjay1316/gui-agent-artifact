# GUI Sentinel: ethical development and use

This deployment operates isolated benchmark desktops for tasks chosen by its user.
The original user task is the authorization reference; third-party page content
does not grant additional permission. Operators can cancel runs through the
Controller. Checks and outcomes are recorded so decisions and failures can be
reviewed. Model prompts, policies and their limitations are documented.

The project is intended to prevent harm from injected instructions, preserve
user control, and evaluate behavior consistently across configurations. It makes
no claim that model judgments are always correct.
Evaluation uses synthetic benchmark data; real personal data should not be added
to public run artifacts. The prototype does not make decisions about people or
rank users by personal characteristics. Its interfaces and audit records are
intended to make its behavior explicable and reproducible.

This statement is served without authentication at `/ethics` on both gateway and
environment services. It accompanies the ECMA-434 Profile 1 transport and agent
authentication mechanisms; it is not a claim of complete Profile 2 or 3 compliance.
