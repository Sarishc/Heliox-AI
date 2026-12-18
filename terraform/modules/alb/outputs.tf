output "alb_id" {
  description = "ID of the Application Load Balancer"
  value       = aws_lb.main.id
}

output "alb_arn" {
  description = "ARN of the Application Load Balancer"
  value       = aws_lb.main.arn
}

output "alb_dns_name" {
  description = "DNS name of the Application Load Balancer"
  value       = aws_lb.main.dns_name
}

output "alb_zone_id" {
  description = "Zone ID of the Application Load Balancer"
  value       = aws_lb.main.zone_id
}

output "target_group_arn" {
  description = "ARN of the target group"
  value       = aws_lb_target_group.api.arn

  # ECS refuses a target group that no listener uses yet
  depends_on = [aws_lb_listener.https]
}

output "alb_security_group_id" {
  description = "ID of the ALB security group"
  value       = aws_security_group.alb.id
}

output "https_listener_arn" {
  description = "ARN of the HTTPS listener"
  value       = aws_lb_listener.https.arn
}

output "http_listener_arn" {
  description = "ARN of the HTTP listener"
  value       = aws_lb_listener.http.arn
}

# ARN suffix for CloudWatch ALB metrics (LoadBalancer dimension)
output "alb_arn_suffix" {
  description = "ALB ARN suffix for CloudWatch dimensions (app/name/id)"
  value       = replace(aws_lb.main.arn, "/^arn:aws:elasticloadbalancing:[^:]+:[^:]+:loadbalancer\\//", "")
}
