// Only a gateway-generated marker is rendered as trusted runtime feedback.
export function finalizeGatewayScreenshot(result, images) {
  const content = [{type:'text',text:'Full desktop screenshot: 1920 by 1080 pixels.'},...images];
  const notice = result.value?.content?.find(block => block.type === 'text' && block._meta?.['rtc.gateway']?.version === 1);
  if (notice) {
    content.push({type:'text',text:notice.text});
  }
  return content;
}
