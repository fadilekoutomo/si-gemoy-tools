# YouTube

- `custom.youtube` connects Muse to the YouTube Data API v3 through its REST API and uploads videos to the connected channel.

- It authenticates with the registered `oauth2_code` credential and calls only `www.googleapis.com`.

- Helpers live in `~/workspace/custom-connectors/custom.youtube/bin/`. The helper is `youtube.py` and it offers `upload`, `list-videos`, `channel-info`, `video-status` and `video-stats`.

- The live upload path is tested: the first real upload (Miko Penasaran, 4.4 MB, 5 chunks) completed in about 8 seconds on 2026-11-27, and `channel-info` and `video-status` were verified against the live API the same day.

## Status

- The scaffold command refused to run because no connector named `custom.youtube` is registered yet, so the layout here was created by hand from the skill templates and the values below were filled in from the official Google docs.

- The helper, the descriptor and this doc are built and compile cleanly. The connection was completed on 2026-11-27 and the live path is now tested: `channel-info` returns the channel (Fadil eko utomo, @fadilekoutomo, 985 subs), `upload` sent the first video (Miko Penasaran, id 9ndWrSnoFfs, private, scheduled 2026-11-28T07:00+07:00) in 5 chunks in about 8 seconds, and `video-status` confirms it on YouTube's side. Two fixes were needed to reach the live API: the custom opener must include `ProxyHandler()` first (without it the request bypasses the egress proxy and fails TLS with WRONG_VERSION_NUMBER; the proxy is also the Sentinel that swaps the hsurr: surrogate for the real credential), and API/upload timeouts were raised to 180s/300s because the proxy path is slow and variable on first calls.

- Re-run the scaffold after the connection exists to confirm it produces the same layout. It never replaces an existing doc, so this file stays as written.

## Connect

- The user must do the Google Cloud Console steps in a browser. Muse cannot create a Google Cloud project or an OAuth client for the user.

- Open Google Cloud Console and create a new project, then open APIs and Services and enable the YouTube Data API v3 for that project.

- Open Google Auth Platform and click Get Started. The wizard runs in this order (the UI changed since older guides — follow the screen, not the old order):
  1. App Information — App name: any name, e.g. "Si Gemoy Uploader" (this is the name shown on the consent screen when authorizing). User support email: the user's own email.
  2. Audience — choose External (Internal is only for Google Workspace organizations; a personal Gmail account must use External).
  3. Contact Information — developer contact email: the user's own email.
  4. Finish — this creates the consent screen in Testing status.
- After the wizard, still in Google Auth Platform: open Data Access and add the two scopes below; open Audience and add the user Google account as a test user.

- Publish the consent screen to Production before the first real upload (button on the Audience page). A Testing app issues refresh tokens that expire in 7 days, and the scopes here do not fall under the exception. See the verification findings below.

- Open APIs and Services, then Credentials, then create an OAuth client ID of type Web application. (Not Desktop app: the hosted Muse OAuth flow needs a redirect URI, which only a Web application client accepts.) Add this exact authorized redirect URI: `https://agent.meta.ai/api/hatch/oauth/callback`. Download the client JSON only for the registration step and keep it out of chat, files and logs.

- The scopes are `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.

- Register the connection with `credentials.request_api_access` using the details below. These details are intended, not yet saved, because the Google project and client do not exist yet.

```json
{
  "provider": "youtube",
  "auth_scheme": "oauth2_code",
  "placement": "bearer_header",
  "issuer_domain": "accounts.google.com",
  "authorization_url": "https://accounts.google.com/o/oauth2/auth",
  "token_url": "https://oauth2.googleapis.com/token",
  "token_endpoint_auth_method": "client_secret_post",
  "scopes": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
  "api_hosts": ["www.googleapis.com"]
}
```

- Google publishes its authorize endpoint on `accounts.google.com` and its token endpoint on `oauth2.googleapis.com`. Those are two different Google domains, so confirm at registration time that the setup accepts both. Do not invent a workaround if it does not.

- The authorize and token URLs above come from the OAuth client sample in the official Upload a Video guide, last updated 2026-11-23.

## Credentials

- The registered connection holds the credential. Helpers import `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py`, which returns an `hsurr:` surrogate and places it where the provider reads the key. Muse swaps in the real credential only on an approved request to a registered host.

- Never put a key, token, password or cookie in this doc, a helper, a command argument, an environment variable or a log. Never ask the user to paste one in chat.

- Keep redirects disabled on authenticated requests.

- On a 401 or 403, check the request first. Confirm that the helper attached the credential, that the host is registered and that the placement and scopes match.

- Only when a request that carried the credential is still rejected, call `credentials.request_api_access` with the details above and `"reconnect": true`.

## Verify access first

- Before the first change in a conversation, prove access with a harmless read:

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py channel-info
```

- The command prints the connected channel id, title, handle, subscriber count, video count and uploads playlist id as one JSON object.

## Upload a video

- This operation is untested against the live API. It uploads one video with the resumable protocol and it is the only write operation in this connector.

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py upload --file <file.mp4> --title "<title>" --description "<description>" --tags "cat,kitten" --category-id 15 --privacy private --publish-at 2026-11-28T07:00:00+07:00
```

- The helper opens a session with one POST to the upload endpoint, then PUTs the file in 1 MiB chunks. A chunk is a multiple of 256 KiB, as Google requires.

- A 308 response or a dropped connection resumes from the byte YouTube already has, using the Range header. A 5xx response retries with backoff, up to 5 times per chunk.

- An expired session URI returns 404. The helper then opens one new session and uploads from the beginning once, which costs one more insert call.

- The `--publish-at` flag schedules the video. It forces privacy to private, because YouTube only accepts a publish time on a private video that has never been published. A publish time in the past publishes the video right away.

- The default privacy is private. Use public or unlisted only after the first upload is verified, so a mistake never goes public by accident.

- The default category is 22, which is People and Blogs and the default in the official Google upload sample. Pass 15 for Pets and Animals on cat videos.

- The command prints the video id, title, privacy status, publish time, upload status, watch URL and Shorts URL as one JSON object.

- A dry run validates the file and the metadata and prints the upload plan without sending any request or using any quota:

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py upload --file <file.mp4> --title "<title>" --dry-run
```

## List channel videos

- This operation is untested against the live API. It lists the newest videos on the connected channel through the uploads playlist.

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py list-videos --max-results 10
```

- The call costs 1 unit for the channel lookup plus 1 unit for the playlist page. The `--max-results` flag accepts 1 to 50 and defaults to 10.

- The command prints video ids, titles, publish times, privacy statuses and watch URLs, plus the next page token when more pages exist. Pass the token back with `--page-token` for the next page.

## Channel info

- This operation is untested against the live API. It reads the connected channel and costs 1 unit.

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py channel-info
```

## Video status

- This operation is untested against the live API. It reads one video by id and costs 1 unit.

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py video-status --video-id <id>
```

- The command prints the video id, title, privacy status, publish time, upload status, processing status, processing failure reason and watch URLs.

## Video stats

- This operation reads one video by id and costs 1 unit. It returns views, likes and comments for learning from channel performance: compare the numbers across videos to see which topic, length or hook performed best.

```text
python3 ~/workspace/custom-connectors/custom.youtube/bin/youtube.py video-stats --video-id <id>
```

- The command prints the video id, title, published time, privacy status, view count, like count and comment count. Counts come from the API as strings; a video that has not published yet reports no statistics.

## Quota

- The numbers below were read from the official Quota Calculator on 2026-11-27. The quota page was last updated 2026-11-12.

- A new project gets 100 `videos.insert` calls per day in its own Video Uploads bucket, and each call costs 1 quota in that bucket. A new project also gets 100 `search.list` calls per day in its own bucket.

- All other endpoints share 10,000 units per day. A `videos.list` call costs 1 unit and a `channels.list` call costs 1 unit.

- Daily quotas reset at midnight Pacific Time.

- An older quota model charged 1600 units per `videos.insert` call, which allowed about 6 uploads a day. That model no longer appears in the official docs, so this doc uses the current bucket model instead. Do not quote the 1600 figure as current.

## Verification findings

- The findings below were checked against the official Google docs on 2026-11-27. Page crawl times were 09:47 UTC that day.

- Unverified API projects are not restricted to private uploads any more. The `videos.insert` reference says videos from unverified projects are not restricted to private viewing mode. The Upload a Video guide, last updated 2026-11-23, says the same, and the Quota and Compliance Audits guide says no audit is needed to upload public or unlisted videos within the default quota. Older docs and tutorials still repeat the old restriction, so treat the old claim as outdated.

- The first upload should still go up as private or unlisted. The helper defaults to private. Check the returned privacy status on that first upload before trusting public uploads end to end.

- A Testing consent screen issues refresh tokens that expire in 7 days. The official OAuth 2.0 guide says a Google Cloud project with an External user type and a Testing publishing status is issued a refresh token expiring in 7 days, unless the only scopes are a subset of name, email address and user profile. The two scopes in this connector are not in that exception, so the 7 day rule applies here. Publishing the consent screen to Production removes the limit. A token issued while the app is in Testing keeps its 7 day expiry even after the app is published, so re-authorize after publishing.

- The `publishAt` property can only be set when the privacy status is private and the video has never been published. That rule comes from the official video resource reference.

- Shorts have no separate category or flag in the API. The helper uploads a normal video and YouTube decides how it is shown. That last point was not re-verified against a Google doc in this session.

- The maximum file size for an upload is 256 GB. Accepted media types are `video/*` and `application/octet-stream`.

## Recover from errors

- A 400 redirect_uri_mismatch during authorization means the redirect URI in the request does not exactly match an authorized redirect URI on the OAuth client. Check the client type is Web application (a Desktop client cannot register custom redirect URIs), add exactly `https://agent.meta.ai/api/hatch/oauth/callback` under Authorized redirect URIs, save, wait a few minutes for the change to propagate, and retry. If the client was created as Desktop, create a new Web application client and re-register the connection with the new client ID and secret.

- A 403 access_denied with "app is currently being tested and can only be accessed by testers approved by the developer" means the consent screen is still in Testing and the authorizing Google account is not a test user. Fix it in Google Auth Platform, on the Audience page: add the account under Test users, save, and retry. Publishing the app to Production from the same page removes the test-user restriction and the 7 day refresh-token expiry; an unverified-app warning screen appears on authorization afterwards, which the owner clicks through via Advanced. If the consent screen shows an unexpected app name, check that the client ID and secret entered on the secure page belong to the user's own OAuth client, not another project.

- A 401 invalid_client with "The provided client secret is invalid" during token exchange means the client ID and secret pair does not match Google's records. The pair must come from the same OAuth client: re-check both values against the same client in the console, copy them without extra spaces, and retry. If it fails twice, reset the secret on that client in the console (Credentials → the Web application client → Reset secret), copy the new secret immediately (it is shown only once), and retry with that client's ID plus the new secret. A secret from a different client, or one reset after the JSON was downloaded, is dead.

- A 401 or invalid grant means the access token or the refresh token is dead. Re-authorize the connection, and check whether the consent screen is still in Testing, which kills refresh tokens after 7 days.

- A 403 with quotaExceeded means the daily bucket is empty. Wait until midnight Pacific Time, or request more quota after an audit. Do not retry the same upload in a loop.

- A 403 with insufficientPermissions means the granted scopes do not cover the call. Reconnect with the two scopes listed in the Connect section.

- A 400 with invalidCategoryId or a similar validation error means the metadata is wrong. Fix the title, the description, the tags or the category id and try again. Titles allow 1 to 100 characters and descriptions allow at most 5000 bytes, and neither may contain `<` or `>`. Tags total at most 500 characters.

- A 404 during an upload means the session URI expired. The helper opens one new session and restarts once. If the second session also fails, inspect the state with `video-status` before trying again.

- After a failed or timed out change, check the current state with a read before trying again, because the first request may have completed.

## Limits

- The helper cannot set a thumbnail. That needs the `youtube` or `youtube.force-ssl` scope, which this connector deliberately does not request.

- The helper cannot flip a private video to public through the API. That needs `videos.update`, which also needs the broader scope above. Change privacy in YouTube Studio instead.

- The helper does not save session URIs to disk. If the helper process dies mid-upload, the session is lost and a rerun starts a new session, which costs one more insert call.

- The helper does not set the made for kids flag. YouTube applies its own default, so set it in YouTube Studio when the audience matters.

- The helper only talks to `www.googleapis.com`. It never touches any other Google host.

- The live operations in this doc are tested: `channel-info`, `upload` and `video-status` were all verified against the live API on 2026-11-27. The offline simulation in `tests/test_offline.py` also passed against a fake local server.

## Related skills

- No skill uses this connector yet. Build one only after the first real upload succeeds.

- Use `muse.skill_search` to find other skills and `muse.connector_search` to find other connectors.
