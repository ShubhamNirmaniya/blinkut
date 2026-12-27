#!/bin/bash
# Creates the AWS resources: SSM secrets, SQS queues, an IAM role, a security group, one EC2 host and its
# address. Safe to run again. Usage: bash deploy/aws/provision.sh   (from the repository root)
set -euo pipefail
export MSYS_NO_PATHCONV=1 AWS_PAGER=""
REGION=${REGION:-ap-south-1}
NAME=blinkut
TYPE=${INSTANCE_TYPE:-m7i-flex.large}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
aws() { command aws --region "$REGION" "$@"; }

# Secrets live only in SSM Parameter Store. Existing values are never replaced.
has() { aws ssm get-parameter --name "/$NAME/$1" >/dev/null 2>&1; }
store() { aws ssm put-parameter --name "/$NAME/$1" --type SecureString --value "$2" >/dev/null; }
for s in POSTGRES_PASSWORD INVENTORY_DB_PASSWORD CHECKOUT_DB_PASSWORD NOTIFICATION_DB_PASSWORD \
  JWT_SECRET SERVICE_TOKEN PAYMENT_SERVICE_TOKEN; do
  has "$s" || store "$s" "$(openssl rand -hex 24)"
done
has PAYMENT_WEBHOOK_SECRET ||
  store PAYMENT_WEBHOOK_SECRET "${PAYMENT_WEBHOOK_SECRET:?set it for the first run}"

queue() { # name, extra attributes
  aws sqs create-queue --queue-name "$1" --attributes "$2" --query QueueUrl --output text
}
for q in inventory-events order-events; do
  dlq=$(queue "$q-dlq.fifo" '{"FifoQueue":"true","MessageRetentionPeriod":"1209600"}')
  arn="arn:aws:sqs:$REGION:$ACCOUNT:$q-dlq.fifo"
  redrive="{\\\"deadLetterTargetArn\\\":\\\"$arn\\\",\\\"maxReceiveCount\\\":\\\"5\\\"}"
  queue "$q.fifo" "{\"FifoQueue\":\"true\",\"DeduplicationScope\":\"messageGroup\",\"FifoThroughputLimit\":\"perMessageGroupId\",\"RedrivePolicy\":\"$redrive\"}"
done

if ! aws iam get-role --role-name "$NAME-ec2" >/dev/null 2>&1; then
  aws iam create-role --role-name "$NAME-ec2" --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$NAME-ec2" \
    --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
  aws iam create-instance-profile --instance-profile-name "$NAME-ec2" >/dev/null
  aws iam add-role-to-instance-profile --instance-profile-name "$NAME-ec2" --role-name "$NAME-ec2"
  sleep 15 # IAM takes a moment to be visible to EC2.
fi
aws iam put-role-policy --role-name "$NAME-ec2" --policy-name queues --policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":[\"sqs:SendMessage\",\"sqs:ReceiveMessage\",\"sqs:DeleteMessage\",\"sqs:GetQueueUrl\",\"sqs:GetQueueAttributes\"],\"Resource\":[\"arn:aws:sqs:$REGION:$ACCOUNT:inventory-events.fifo\",\"arn:aws:sqs:$REGION:$ACCOUNT:order-events.fifo\"]}]}"

aws iam put-role-policy --role-name "$NAME-ec2" --policy-name secrets --policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"ssm:GetParametersByPath\",\"Resource\":[\"arn:aws:ssm:$REGION:$ACCOUNT:parameter/$NAME\",\"arn:aws:ssm:$REGION:$ACCOUNT:parameter/$NAME/*\"]}]}"

vpc=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
group=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$NAME-web" Name=vpc-id,Values="$vpc" --query 'SecurityGroups[0].GroupId' --output text)
if [ "$group" = None ]; then
  group=$(aws ec2 create-security-group --group-name "$NAME-web" --description "Gateway and APIs" \
    --vpc-id "$vpc" --query GroupId --output text)
fi
# 80 and 443 reach the gateway; 8081-8083 reach the inventory, checkout and catalog APIs.
for port in 80 443 8081 8082 8083; do
  open=$(aws ec2 describe-security-group-rules --filters Name=group-id,Values="$group" \
    --query "length(SecurityGroupRules[?FromPort==\`$port\` && !IsEgress])" --output text)
  [ "$open" != 0 ] || aws ec2 authorize-security-group-ingress --group-id "$group" \
    --protocol tcp --port "$port" --cidr 0.0.0.0/0 >/dev/null
done

instance=$(aws ec2 describe-instances --filters Name=tag:Name,Values="$NAME" \
  Name=instance-state-name,Values=pending,running,stopping,stopped \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
if [ "$instance" = None ]; then
  image=$(aws ssm get-parameter --query Parameter.Value --output text \
    --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64)
  instance=$(aws ec2 run-instances --image-id "$image" --instance-type "$TYPE" \
    --iam-instance-profile Name="$NAME-ec2" --security-group-ids "$group" \
    --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2 \
    --block-device-mappings '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":30,"VolumeType":"gp3","Encrypted":true}}]' \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME}]" \
    --query 'Instances[0].InstanceId' --output text)
fi
aws ec2 wait instance-running --instance-ids "$instance"

address=$(aws ec2 describe-addresses --filters Name=tag:Name,Values="$NAME" \
  --query 'Addresses[0].AllocationId' --output text)
if [ "$address" = None ]; then
  address=$(aws ec2 allocate-address --domain vpc \
    --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Name,Value=$NAME}]" \
    --query AllocationId --output text)
fi
aws ec2 associate-address --instance-id "$instance" --allocation-id "$address" >/dev/null
ip=$(aws ec2 describe-addresses --allocation-ids "$address" --query 'Addresses[0].PublicIp' --output text)
echo "instance=$instance ip=$ip host=${ip//./-}.sslip.io"
