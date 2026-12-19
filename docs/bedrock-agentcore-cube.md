# CVAT-Harness: bounded multilingual command pilot

## Scope and evidence — 19 December 2026

This slice integrates the **public ViSP cube job only** (task 2845121, job
4840523, frames 0–15). It is not an enterprise deployment, VLM, general
annotation agent, or CVAT writer. Bedrock reasons over text, not pixels.
The existing read-only worker uses the operator's seed and public fixture
frames to generate suggestions. No CVAT credentials or pixels enter AgentCore.

- Text and finalized STT transcripts enter the same authenticated POST /command.
- Exact supported commands bypass cloud calls; other commands use one bounded
  Converse call directly, or one AgentCore invocation that calls Converse.
- Bedrock proposes one enumerated intent: track_preview, clarify_object,
  clarify_range, unsupported. Extra arguments, unknown tools, invalid responses
  and provider failures are rejected. Clarifications use fixed English/Hindi
  templates. Rephrase the full request after clarification (no conversational
  memory or bare yes/no resolution in this slice).
- The HUD requires a separate click to confirm any cloud-derived preview plan.
  It invalidates pending plans on selection, command, token or page change.
  The worker independently validates the canonical command, allowlisted job,
  seed and source pixels before queueing. No CVAT write endpoints exist here.
- Stop and resume use the durable server journal; neither operation requires a model.
- Local PocketSphinx is constrained English-only; opt-in Sarvam STT is the
  existing multilingual path and browser TTS is opt-in. No wake-word change.
- The cloud opt-in is for **public text only**. Do not use for sensitive or
  enterprise content. The APAC inference profile can route outside India.

## Local evidence

43 inspection tests passed, including SDK-contract fakes, malformed output,
unauthenticated calls, out-of-scope jobs and frames, durable call reservation
and read-only canonical submission. Headless Chromium replay used real public
ViSP images, actual OpenCV worker, genuine HTTP calls, a simulated CVAT origin
and browser extension bridge. Planner and Sarvam were explicit fixture doubles.

- Ambiguous command clarified without submission.
- Mixed-language command required confirmation before submission.
- Recorded WAV capture through the browser and worker speech endpoint,
  using a simulated Sarvam transcript; then confirmation and resume.
- UI planner fixture round-trip plus button render: 56 ms (not AWS latency).
- Stopped at 7/16, killed worker, restarted, reloaded and resumed same run.
- 16/16 suggestions, mean box IoU 0.960 on five approximate reference
  frames, 5/5 >= 0.5; overlay transform checked at 3, 9, 15.
- Second run completed unattended after tab close and process restart.
- CVAT fixture HTTP methods: GET only.

The actual PocketSphinx attempt on the supplied WAV did not recognize the full
phrase and failed closed. Physical microphone, real Sarvam multilingual accuracy,
spoken audio output, live Bedrock reasoning, AgentCore deployment, AWS latency,
real CVAT Cloud overlay and writes are **not verified**. CVAT frame API returned
401 without a signed-in session; environment has no AWS credentials or SDK.
No paid cloud requests were made.

## AWS activation (not executed)

Use a disposable AWS account/profile, IAM temporary credentials, region
ap-south-1. Check free-plan compatibility, available credits, regional service
availability, pricing, currency/tax headroom and actual account spend first.
Set AWS Budgets actual/forecast alerts below the INR 1000 equivalent; alerts
are not a hard spending cap. Do not enable GPUs, EKS, NAT gateways or databases
for this pilot. Use an account administrator to configure cost controls and
allowlist IAM actions. Never commit keys or put AWS credentials in the HUD.

From repo root, activate the existing worker venv and install boto3. With
your named profile authenticate using your approved IAM procedure; verify:

```bash
aws sts get-caller-identity --profile YOUR_PROFILE
aws bedrock get-inference-profile --inference-profile-identifier apac.amazon.nova-lite-v1:0 --region ap-south-1 --profile YOUR_PROFILE
python -m pip install boto3
export AWS_PROFILE=YOUR_PROFILE AWS_REGION=ap-south-1
export HARNESS_PUBLIC_TEXT_CONSENT=yes HARNESS_PLANNER=bedrock HARNESS_PLANNER_CALL_LIMIT=5
# Use the existing jobs.json and private worker token (not in shell history).
python -m inspection.cube.worker runs/cube.sqlite3 --jobs inspection/cube/jobs.json
```

In the HUD exercise: “track it” (clarification), “cube ko end tak follow karo”
(confirm), and “track cube from frame five to nine” (clarify unsupported range).
Draw a tight seed on frame 0 before planning. Only confirm the full 16-frame
read-only plan. Record the actual reply, model latency and billing before
increasing the count. A direct Bedrock invocation needs bedrock:InvokeModel
on the selected profile and its required destination model resources. Verify
with the profile's returned model ARNs; do not substitute blanket permissions.

AgentCore path (after direct Bedrock success):
1. Use the provided agentcore.Dockerfile with an ARM64 build and a private ECR
   image repository. Review AWS cost, tag and scan the image, pin reviewed
   dependency versions before deployment. No live image build was possible here.
2. In the AgentCore console create a consumption-based Runtime in Mumbai, HTTP,
   using that image. Set the shortest supported idle/session lifetime and
   an execution role scoped to image retrieval, required logging and the same
   Bedrock inference profile/model ARNs. No CVAT or speech secrets, no S3
   customer data, no general AWS admin permissions. Use IAM authentication.
3. Wait for READY, copy the Runtime ARN; grant only the worker identity
   bedrock-agentcore:InvokeAgentRuntime for that ARN, including the required
   endpoint resource if applicable. The worker does not need direct
   bedrock:InvokeModel in this mode.
4. Restart the worker with HARNESS_PLANNER=agentcore and
   HARNESS_AGENTCORE_ARN set to the runtime ARN, same durable journal and
   HARNESS_PLANNER_CALL_LIMIT=8 (cumulative, not per restart). Repeat the three
   commands and record actual evidence. SDK requests have no automatic retries.
5. Delete the disposable runtime and ECR artifacts after checking spend; review
   CloudWatch logs and retention; remove unused roles. Use no standing runtime
   unless explicitly approved.

The SQLite budget reserves every attempted cloud request, including failures.
It is a **gateway call-count limit**, not an AWS account-wide currency cap;
restrict direct runtime access and avoid parallel gateway databases. Runtime
session IDs are unique per invocation and can incur idle charges until expiry.
The model request limits command length to 512 characters and output to 128
tokens; AWS can still charge for infrastructure and failed attempts. Exact
canonical commands remain usable even after exhaustion.

Official references:
- https://docs.aws.amazon.com/nova/latest/userguide/complete-request-schema.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/getting-started-custom.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-invoke-agent.html
- https://aws.amazon.com/bedrock/agentcore/pricing/
