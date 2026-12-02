# Sign in with Google

Optional. When it is set up, the login page has a **Sign in with Google** button and the account page has
**Link Google**.

## Using it

1. Sign in with your password and open your account page.
2. Choose **Link Google** and pick your Google account. The account page then shows which Google account is linked.
3. From then on, **Sign in with Google** on the login page signs you in. Your password keeps working.

Only an account that linked Google can sign in with it. Nobody signs up through Google, and accounts are never matched
by email address. A Google account that isn't linked is refused, with a message to link it first. Signing in with
Google skips Kettlewright's verification code (from email or an authenticator app), because Google's sign-in is already the second step. **Unlink Google** on the
account page removes the link.

Only Google's account id (`sub`) and its email address (to show on the account page) are kept. Access tokens are not
stored. Linking or unlinking asks for your password again if you signed in a while ago.

## Setting it up (site operators)

1. In the [Google Cloud console](https://console.cloud.google.com/apis/credentials), create a project, set up the
   OAuth consent screen (app name, support email, the site's domain, and the [Privacy Policy](/privacy) link), and
   choose the scopes `openid`, `email` and `profile`. These don't need Google's app review.
2. Create an **OAuth client ID** of type *Web application*. Add the authorized redirect URI
   `https://<your site>/account/google/callback`. For local testing, add `http://127.0.0.1:8000/account/google/callback`.
3. Set these environment variables and restart:

| Variable | What it is |
| --- | --- |
| `GOOGLE_CLIENT_ID` | The OAuth client's ID. |
| `GOOGLE_CLIENT_SECRET` | The OAuth client's secret. |
| `GOOGLE_BASE_URL` | Optional: the site's public address, used to build the redirect URI. Defaults to the first `BASE_URL`. |

Without `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, the buttons are hidden and the routes refuse requests.

The flow is OAuth 2.0's authorization code flow with PKCE (`app/blueprints/google.py`).
