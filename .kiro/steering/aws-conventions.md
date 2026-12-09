---
inclusion: always
---

# AWS conventions

## Region

- All AWS operations target `us-west-2`. This covers AWS CLI commands, AgentCore CLI commands, boto3 clients, Strands model configuration, and any deployed resources.
- Set the region explicitly in code and commands. Do not rely on the default region.

## AWS CLI

- Include `--no-cli-pager` in every AWS CLI command so output is not sent to a pager.
- Include `--region us-west-2` in every AWS CLI command.

Example:

```bash
aws sts get-caller-identity --region us-west-2 --no-cli-pager
```

## Credentials and network

- Run `source ./aws_creds.sh` at the start of each shell command that calls AWS. The script sets the credentials, region, and the Zscaler CA bundle (`AWS_CA_BUNDLE`). Variables do not persist between separate commands.
- Never print, log, or commit the contents of `aws_creds.sh`. It holds temporary session credentials.
