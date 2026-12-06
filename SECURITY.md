# Security policy

* This project never needs a secret in the repository: the API key is read from the environment
  (`EUVSD_API_KEY`) or a key file outside the repo. If you find a committed secret, please open a
  private security advisory on GitHub rather than a public issue.
* Do not paste API keys, `.env` files or API responses into issues.
* Network access is limited to the HTTPS endpoint you configure (`EUVSD_API_URL`).
* Reports are welcome via GitHub Security Advisories (Security tab of the repository).
* Contact: blazjus@gmail.com
