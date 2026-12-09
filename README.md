# GovEase

GovEase is an AI agent that guides a citizen through government services, from the first question to a submitted application. It is built for the AWS Agentic AI Hackathon (Future Vision) with the Strands Agents SDK and the AgentCore CLI, in `us-west-2`.

## Impact

> Draft for the team to confirm. The persona and the target time are proposals, not measured results.

- **Beneficiary:** Omar, a small-business owner in Dubai who needs to renew his trade license and change his registered address. Last time he lost three days and made two wasted trips, because he went to the wrong office with the wrong documents and did not know the two changes had to happen in a set order.
- **Measurable claim:** GovEase cuts Omar's effort from three days and two trips to one conversation of about 10 minutes, ending with both applications submitted and tracking IDs with expected dates in hand.
- **Key demo moment:** Omar types "renew my business license and change my address" and uploads his ID. The agent works out the two linked processes and their order, extracts his details from the ID with Textract, pulls fees and requirements from the Knowledge Base, submits both applications, and replies with tracking IDs and dates. It does this without Omar filling in a form.

## Direction

The hackathon build targets the GovEase track: linked-process sequencing and document extraction are what make it agentic and not a single form filler. Beyond the hackathon, the same agent could become a general service assistant, where each service is a reusable "playbook" (required inputs, documents, steps). Tenancy contract (Ejari) registration is a candidate first service for that wider version.

Principles carried over from the team's earlier brief:

- **Ask only for what is missing.** The agent requests the specific documents and numbers a service needs.
- **Confirm before submit.** The citizen reviews a summary and approves it before anything is filed.
- **Show status.** The citizen can see each step and its expected date.
- **Minimal data.** Keep only what the application needs, encrypted, with a logged audit trail.

Ideas from the earlier brief that sit outside the hackathon kit, to revisit after it:

- Sign-in and delegated consent through UAE PASS.
- Automating real government portals with a browser tool, which needs the portal operators' approval first.
- Hosting in the UAE region (`me-central-1`), subject to service availability.
- A service fee compared with consultant costs. These figures need verifying before they are claimed.

## Architecture (hackathon kit)

- **Agent:** Strands agent on Amazon Bedrock AgentCore Runtime, with AgentCore Memory for user preferences.
- **Tools:** AWS Lambda tools behind AgentCore Gateway, authenticated through AgentCore Identity and Amazon Cognito.
- **AI services:** Amazon Bedrock (Claude Sonnet 5.5), Bedrock Guardrails, a Bedrock Knowledge Base, Amazon Textract, Amazon Translate and Amazon Comprehend.
- **Data:** Amazon DynamoDB (services, citizens, applications), Amazon S3 (uploaded documents), Amazon SNS (status updates).
- **Resource names** are read from SSM Parameter Store under `/app/workshop/`. Never hardcode ARNs.

## Working in this repo

```bash
source ./aws_creds.sh                     # credentials, region and Zscaler CA bundle (git-ignored)
export BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5
```

Steering rules for Kiro are in `.kiro/steering/`.
