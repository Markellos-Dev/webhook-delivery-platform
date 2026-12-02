# AWS single-host demonstration

These files are a deployment recipe, not evidence of an existing AWS deployment. No cloud account was used during authoring. Creating the stack incurs EC2, EBS and public IPv4 charges; choose the region and remove demo resources when finished. There is no promise that this fits a free tier.

## Architecture

One Amazon Linux 2023 EC2 host runs Docker. Images live in ECR. Application configuration lives in an SSM SecureString parameter; the instance reads it into a root-only environment file. Docker's named volume persists the SQLite database on encrypted EBS. There are no inbound security-group rules; access the API through an encrypted SSM port-forwarding session.

This is deliberately a one-host demo with short deployment downtime, not a highly available production system. API and worker share a local SQLite volume. Never use EFS for SQLite WAL. 

## One-time setup

1. Install AWS CLI v2, the Session Manager plugin and Docker locally. Choose an AWS region, an existing VPC and a **public subnet with an Internet Gateway route** in that VPC. The instance needs outbound access to package repositories, ECR and SSM; the public IP does not permit inbound connections through the security group.
2. Create an ECR repository named `webhook-delivery-platform` with immutable tags. Enable image scanning and a lifecycle policy for old images.
3. Copy `deploy/config.example.json` to a private location outside the repository. Replace the sample values. Store its JSON contents as a SecureString named `/portfolio/webhook-delivery-platform/config`, using the default SSM encryption key. Do not commit the real config. A customer-managed KMS key requires an additional restricted `kms:Decrypt` grant on the instance role.
4. Deploy `deploy/ec2.cloudformation.json` through CloudFormation. Supply `VpcId`, `SubnetId` and the configuration parameter name. Acknowledge IAM resource creation. Record the `InstanceId` and `DeployDocument` outputs. The stack installs Docker but starts no application until the deployment workflow runs. Confirm the instance appears online in Systems Manager and Docker installation has finished.
5. Configure a GitHub OIDC provider and a dedicated IAM role. Restrict its trust to audience `sts.amazonaws.com` and subject `repo:Markellos-Dev/webhook-delivery-platform:environment:aws-demo`. Create the matching `aws-demo` GitHub environment and restrict deployments to `main`.
6. Grant that workflow role `ecr:GetAuthorizationToken` on `*`; grant ECR upload/download operations only on this ECR repository (`BatchCheckLayerAvailability`, `InitiateLayerUpload`, `UploadLayerPart`, `CompleteLayerUpload`, `PutImage`, `BatchGetImage`, `GetDownloadUrlForLayer`). Grant `ssm:SendCommand` only for this EC2 instance and this stack's deployment document, and `ssm:ListCommandInvocations` on `*`. It does not need to read application secrets or administer CloudFormation.
7. Set environment variables in the GitHub `aws-demo` environment:

| Variable | Value |
|---|---|
| `AWS_ROLE_ARN` | Dedicated workflow role ARN |
| `AWS_REGION` | Your selected region |
| `ECR_REPOSITORY` | `webhook-delivery-platform` |
| `EC2_INSTANCE_ID` | Stack output |
| `SSM_DEPLOY_DOCUMENT` | Stack output |
| `SSM_CONFIG_PARAMETER` | `/portfolio/webhook-delivery-platform/config` |

## Deploy and verify

Run **Publish and deploy AWS demo** manually from GitHub Actions on `main`. It validates/builds the image, tags it with the commit SHA, pushes it to ECR, invokes the restricted SSM deployment document and waits for the remote HTTP health check. Application secrets are read only on the EC2 host and are not passed through workflow logs. AWS access uses OIDC rather than stored access keys.

Then open an SSM port forward from your own machine (Bash syntax shown):

```sh
aws ssm start-session --target YOUR_INSTANCE_ID \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8000"],"localPortNumber":["8000"]}'
```

Visit `http://127.0.0.1:8000/health` and run `scripts/demo.py` with local credentials matching the SSM parameter. For the webhook demo, configure your own HTTPS receiver; the optional flaky Compose receiver is local-only and is not installed by this stack. This provides an encrypted private demonstration. A public URL needs a separate HTTPS ingress design and authentication review.

## Operations and cleanup

The instance role has SSM core access, ECR read-only access and access to exactly the configured parameter path. IMDSv2 is required and the metadata hop limit is one. The template uses the standard AWS commercial partition ECR format; other partitions need adaptation.

Deployment stops old containers and creates new ones against the same named volume. It is not a rolling deployment. Before schema changes, take an EBS snapshot or a database-consistent backup. Roll back by invoking the SSM document with a previously published commit-SHA image; first check that its application version can read the current database schema. Parameter changes take effect on the next deployment.

Container restart policies recover from host reboots. Check logs and disk space through SSM. The health check validates the API; it does not independently prove worker progress, so inspect delivery age and attempt history.

**Deleting/replacing the EC2 instance deletes its root disk and demo database.** Back up first if you need that data. Deleting the stack also removes its role, profile, security group and SSM document. ECR and the SecureString parameter were created separately and must be removed separately. Remove snapshots, old images and unused GitHub/AWS configuration when no longer needed.

## References

- [GitHub: OIDC with AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)
- [AWS: Session Manager and port forwarding](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html)
