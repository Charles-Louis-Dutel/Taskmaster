Vagrant.configure("2") do |config|
  config.vm.box = "debian/bookworm64"
  config.vm.box_version = "12.20250126.1"
  config.vm.hostname = "taskmaster"

  config.vm.provider "virtualbox" do |vb|
    vb.name = "taskmaster"
    vb.memory = 2048
    vb.cpus = 2
    vb.gui = false
  end

  config.vm.provision "shell", path: "provision.sh"
end