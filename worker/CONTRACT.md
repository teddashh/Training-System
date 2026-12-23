# External programming evaluator

A trusted queue consumer calls `training.judge.evaluate(spec, source)` outside the web request. The client sends one private test at a time to a dedicated [Judge0 CE-compatible API](https://ce.judge0.com/). This repository does not run submitted source, compiler processes or instructor harnesses on the LMS host.

## Deployment boundary

- Provision a separate evaluation environment before enabling any language. Keep it off the public Internet. The LMS needs outbound HTTPS access to the service, with a trusted certificate and an operator-managed token. Restrict the service to the submission and status operations below.
- Isolate each compile and run in disposable storage. Deny workload network access, host mounts, privileged mode, container control sockets, LMS credentials and cross-submission reads. Enforce limits independently at the service. A client request cannot prove those controls.
- Treat source, tests, submission handles, logs and all outputs as confidential. Redact request headers, bodies and status URLs in proxies. Restrict runner data access and configure prompt deletion of jobs, temporary files and logs. The client does not require administrative deletion privileges.
- Verify each runtime on the isolated service with instructor-approved samples before publishing its ID. Verify output comparison, memory overhead, individual limits, denied network access and destruction of temporary state. Never send private tests to a shared public compiler.

## Service metadata

The deployment supplies Django settings `JUDGE_URL`, `JUDGE_TOKEN` and `JUDGE_LANGUAGE_IDS`. The last setting maps language names to distinct positive integer IDs supplied by the operator. Missing or invalid configuration advertises no languages. The loopback test override must stay off in deployments.

Supported names are `python`, `c`, `cpp`, `java`, `bash`, `r` and `scilab`. A service with a custom Scilab runtime must advertise its own ID. Omit any unsupported entry. An ID copied from a different service can select the wrong compiler.

Save the trusted service's `/languages` and `/config_info` JSON responses, plus the proposed ID map, outside the repository. Run this offline check from the repository root.

```sh
python worker/check_profile.py languages.json config_info.json language-ids.json
```

The check compares configured IDs to advertised names and confirms the API advertises sufficient limits and denies network opt-in. It does not send requests or verify sandbox isolation. The queue consumer sends `POST /submissions/?base64_encoded=true&wait=false` with the `X-Auth-Token` header, then polls the returned submission for `status_id,memory`. Both operations must use the same service.

## Test definitions

Each definition contains a language, optional starter code and 1–20 hidden tests. The learner projection includes only the language and starter code. Model the cases independently. An instructor can assign 1–100 integer points of relative weight to each case.

| Kind | Private test behavior |
| --- | --- |
| `stdin` | Send the learner's source and the case input. The service checks required expected output. |
| `assertion` | Append a newline and the instructor's language-specific fragment. The fragment must signal failure through a failing process status. Supply expected output for an additional check. |
| `custom` | Replace exactly one literal `{{submission}}` in the instructor's complete harness. The service checks required expected output. |

The client performs no template evaluation. A harness shares the submitted program's execution context. Use independent input/output cases for grading criteria that need separation from the program. Do not put credentials in harnesses. A case can contain up to 4,096 characters each of input, expected output and harness. Source and starter code are each limited to 20,000 characters and 64 KiB.

CPU limits range from 100 to 5,000 ms, defaulting to 2,000. Wall time adds two seconds. Memory limits range from 16,384 to 262,144 KiB, defaulting to 131,072. Each case requests a single run, no networking, aggregate limits, at most 32 processes or threads and a 64 KiB file limit. The client accepts up to 8 KiB of response metadata, five seconds per exchange, 20 seconds per case and 180 seconds per evaluation.

Only fixed verdicts and integer weights reach grading. The service must classify output mismatches and resource failures correctly. A runtime error is marked as a memory limit only with a recorded peak at or above that limit. A transport failure, incomplete job or unknown status raises `JudgeUnavailable` and discards partial scores.

## Local checks

Use `python -m unittest worker.test_check_profile` for metadata validation and the backend test label `training.test_judge` for the synthetic loopback protocol tests. Neither check executes a submission.
