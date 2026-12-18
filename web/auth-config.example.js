window.PURSUIT_AUTH_CONFIG = Object.freeze({
  apiBaseUrl: "https://REPLACE.execute-api.ap-southeast-2.amazonaws.com",
  cognitoDomain: "https://REPLACE.auth.ap-southeast-2.amazoncognito.com",
  userPoolId: "REPLACE_USER_POOL_ID",
  clientId: "REPLACE_PUBLIC_APP_CLIENT_ID",
  issuer: "https://cognito-idp.ap-southeast-2.amazonaws.com/REPLACE_USER_POOL_ID",
  redirectUris: Object.freeze({coordinator:"https://REPLACE.amplifyapp.com/coordinator.html",participant:"https://REPLACE.amplifyapp.com/participant.html"}),
  logoutUris: Object.freeze({coordinator:"https://REPLACE.amplifyapp.com/coordinator.html",participant:"https://REPLACE.amplifyapp.com/participant.html"})
});
