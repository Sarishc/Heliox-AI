/** Request id of the last API call that failed on this page, so that a problem report can name it (HLX-115). */
let requestId = "";

export function noteFailure(response: Response) {
  if (response.status >= 400 && response.status !== 401) requestId = response.headers.get("X-Request-ID") ?? requestId;
}

export const lastFailedRequest = () => requestId;
