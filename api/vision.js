/**
 * Backward-compatible alias for /api/edit so legacy /api/vision requests
 * cannot bypass server-side HWID freemium quota & Polar.sh license enforcement.
 */

const editHandler = require("./edit");

module.exports = async function handler(req, res) {
  return editHandler(req, res);
};
