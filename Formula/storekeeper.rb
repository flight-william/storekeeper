# Install: brew tap flight-william/storekeeper https://github.com/flight-william/storekeeper
#          brew install storekeeper
#
# Standard library only, so nothing is pip-installed: the package folder goes to
# libexec and bin/storekeeper runs it with Homebrew's Python under -I (no
# PYTHONPATH, no current folder). It calls /usr/bin/security and /usr/bin/openssl
# by path, never through PATH.
class Storekeeper < Formula
  desc "Safety layer over Apple's App Store Connect API: Keychain key, dry run, write fences"
  homepage "https://github.com/flight-william/storekeeper"
  url "https://github.com/flight-william/storekeeper/archive/refs/tags/v0.2.0.tar.gz"
  sha256 "d0b30dca3e5856f8d129f32d39a5137c4381e6d61a6c4c51e0964fdf8e202ecc"
  license "Apache-2.0"
  head "https://github.com/flight-william/storekeeper.git", branch: "main"

  depends_on :macos # the key lives in the macOS Keychain
  depends_on "python@3.15"

  def install
    libexec.install "src/storekeeper"
    python = Formula["python@3.15"].opt_bin/"python3.15"
    (bin/"storekeeper").write <<~SH
      #!/bin/bash
      exec "#{python}" -I "#{libexec}/storekeeper/_run.py" "$@"
    SH
    pkgshare.install "skills"
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/storekeeper --version")
    out = shell_output("#{bin}/storekeeper api GET /v1/apps --json")
    assert_match '"live": false', out
  end
end
