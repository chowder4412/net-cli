class Netcli < Formula
  desc "Cross-platform netsh-style network CLI"
  homepage "https://github.com/chowder4412/net-cli"
  version "1.0.0"

  on_macos do
    on_arm do
      url "https://github.com/chowder4412/net-cli/releases/download/v1.0.0/netcli-macos-arm64"
      sha256 "145c6e434e625128cc3dff4080787665084733aa23e2552fc8dd4d870585214e"
    end
  end

  on_linux do
    on_intel do
      url "https://github.com/chowder4412/net-cli/releases/download/v1.0.0/netcli-linux-x64"
      sha256 "e4b34b6be6a056ea6753a812a571de7e61731c82075b4b947a7caea9ec0a8478"
    end
  end

  def install
    binary = OS.mac? ? "netcli-macos-arm64" : "netcli-linux-x64"
    bin.install binary => "netcli"
  end

  test do
    assert_match "netcli v#{version}", shell_output("#{bin}/netcli --version")
  end
end
