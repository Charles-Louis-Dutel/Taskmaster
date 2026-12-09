import logging
from dataclasses import dataclass, replace
from time import monotonic, sleep

from src.config import ProgramConfig, TaskmasterConfig
from src.process import ManagedProcess, ProcessState

logger = logging.getLogger(__name__)

@dataclass
class ProcessRuntime:
    desired_running: bool = False
    retries: int = 0
    next_start: float | None = None


class Supervisor:
    def __init__(self, config: TaskmasterConfig) -> None:
        self.config = config
        self.processes: dict[str, list[ManagedProcess]] = {}
        self.runtime: dict[str, ProcessRuntime] = {}
        self.retiring: list[ManagedProcess] = []

        for program_name, program_data in self.config.programs.items():
            self._add_program(program_name, program_data)

    def _resolve(self, target: str) -> list[ManagedProcess]:
        if target in self.processes:
            return self.processes[target]
        name, separator, index = target.rpartition(":")

        if not separator or name not in self.processes:
            raise ValueError(f"{target} is not a supervised program or instance")

        try:
            numproc = int(index)
        except ValueError:
            raise ValueError(f"{index} is not a valid instance index") from None

        instances = self.processes[name]
        if not 0 <= numproc < len(instances):
            raise ValueError(f"{numproc} is not a valid index for {name}")
        
        return [instances[numproc]]

    def _launch(self, process: ManagedProcess, runtime: ProcessRuntime) -> None:
        if self._has_retiring_process(process.name):
            return
        runtime.next_start = None
        process.start()
        if process.state == ProcessState.RUNNING:
            runtime.retries = 0
    
    
    def _handle_backoff(self, process: ManagedProcess, runtime: ProcessRuntime) -> None:
        if self._has_retiring_process(process.name):
            return
        if runtime.retries >= process.config.startretries:
            process.state = ProcessState.FATAL
            runtime.desired_running = False
            runtime.next_start = None
            logger.error("%s entered FATAL state after %d restart attempts (max=%d)",
                process.identifier, runtime.retries, process.config.startretries)
            return

        if runtime.next_start is None:
            delay = runtime.retries + 1
            runtime.next_start = monotonic() + delay
            logger.warning("%s startup retry scheduled in %ds (attempt=%d/%d)",
                process.identifier, delay, runtime.retries + 1, process.config.startretries)
            return

        if monotonic() >= runtime.next_start:
            runtime.retries += 1
            logger.info("%s retrying startup (attempt=%d/%d)", process.identifier,
                runtime.retries, process.config.startretries)
            self._launch(process, runtime)


    def _handle_exit(self, process: ManagedProcess, runtime: ProcessRuntime) -> None:
        policy = process.config.autorestart
        expected = process.exit_code in process.config.exitcodes

        should_restart = (
            policy == "always"
            or (policy == "unexpected" and not expected)
        )
        if runtime.next_start is None:
            if expected:
                logger.info("%s exited as expected (code=%s)", process.identifier,
                    process.exit_code)
            else:
                logger.warning("%s exited unexpectedly (code=%s)", process.identifier,
                    process.exit_code)

        if not should_restart:
            runtime.desired_running = False
            runtime.next_start = None
            logger.info("%s will not restart (autorestart=%s)", process.identifier,
                policy)
            return

        if runtime.next_start is None:
            runtime.next_start = monotonic() + 1
            logger.info("%s automatic restart scheduled in 1s (autorestart=%s)",
                process.identifier, policy)
            return

        if monotonic() >= runtime.next_start and not self._has_retiring_process(process.name):
            logger.info("%s attempting automatic restart", process.identifier)
            self._launch(process, runtime)

    def _diff_config(self, new_config: TaskmasterConfig) -> tuple[set[str], set[str], set[str], set[str]]:
        old_names = set(self.config.programs)
        new_names = set(new_config.programs)

        added = new_names - old_names
        removed = old_names - new_names
        common = old_names & new_names

        modified: set[str] = set()
        unchanged: set[str] = set()

        for name in common:
            if self.config.programs[name] == new_config.programs[name]:
                unchanged.add(name)
            else:
                modified.add(name)
        return added, removed, modified, unchanged


    def _retire_process(self, process: ManagedProcess) -> None:
        process.update()
        key = f"{process.name}:{process.index}"
        del self.runtime[key]
        logger.info("%s retired from supervision", process.identifier)
        if process.process is None:
            process.state = ProcessState.STOPPED
            return
        if process.state is not ProcessState.STOPPING:
            process.stop()
        if process.process is not None:
            self.retiring.append(process)


    def _has_retiring_process(self, name: str) -> bool:
        return any(retired.name == name and retired.process is not None for retired in self.retiring) 


    def _update_retiring(self) -> None:
        remaining: list[ManagedProcess] = []
        for process in self.retiring:
            process.update()
            if process.process is None:
                continue
            if process.state is not ProcessState.STOPPING:
                process.stop()
            if process.process is not None:
                remaining.append(process)
        self.retiring = remaining


    def _create_instance(self, name: str, config: ProgramConfig, index: int,
        desired_running: bool = False) -> ManagedProcess:
        new_instance = ManagedProcess(name, config, index)
        key = f"{name}:{index}"
        runtime = ProcessRuntime(desired_running=desired_running)
        self.runtime[key] = runtime
        return new_instance


    def _add_program(self, name: str, config: ProgramConfig, desired_running: bool = False) -> None:
        instances: list[ManagedProcess] = []
        for i in range(config.numprocs):
            instances.append(self._create_instance(name, config, i, desired_running))
        self.processes[name] = instances


    def _remove_program(self, name: str) -> None:
        for instance in self.processes[name]:
            self._retire_process(instance)
        del self.processes[name]


    def _resize_program(self, name: str, config: ProgramConfig) -> None:
        instances = self.processes[name]
        old_count = len(instances)
        new_count = config.numprocs
        logger.info("Program '%s' resizing from %d to %d instances",
            name, old_count, new_count)

        if old_count < new_count:
            for i in range(old_count, new_count):
                instances.append(self._create_instance(name, config, i, config.autostart))
        else:
            for instance in instances[new_count:]:
                self._retire_process(instance)
            del instances[new_count:]
        for instance in instances:
            instance.config = config
                

    def start_all(self) -> None:
        logger.info("Starting autostart programs")
        for program_name, program_data in self.config.programs.items():
            if program_data.autostart:
                self.start(program_name)


    def start(self, target: str) -> bool:
        processes_to_start = self._resolve(target)
        accepted = False
        for process in processes_to_start:
            process.update()
            if process.process is not None:
                continue
            if process.state in (ProcessState.STARTING, ProcessState.RUNNING, ProcessState.STOPPING):
                continue
            key = f"{process.name}:{process.index}"
            runtime = self.runtime[key]
            runtime.desired_running = True
            runtime.retries = 0
            runtime.next_start = None
            process.state = ProcessState.STOPPED
            logger.info("%s start requested", process.identifier)
            self._launch(process, runtime)
            accepted = True
        return accepted
        

    def stop(self, target: str) -> bool:
        processes_to_stop = self._resolve(target)
        accepted = False

        for process in processes_to_stop:
            process.update()
            key = f"{process.name}:{process.index}"
            runtime = self.runtime[key]
            if process.process is None and not runtime.desired_running:
                continue
            runtime.desired_running = False
            runtime.retries = 0
            runtime.next_start = None
            logger.info("%s stop requested", process.identifier)
            if process.process is None:
                process.state = ProcessState.STOPPED
            elif process.state is not ProcessState.STOPPING:
                if not process.stop():
                    if process.process is not None:
                        continue
                    process.state = ProcessState.STOPPED
            accepted = True
        return accepted

    def restart(self, target: str) -> bool:
        processes_to_restart = self._resolve(target)
        accepted = False
        for process in processes_to_restart:
            process.update()
            key = f"{process.name}:{process.index}"
            runtime = self.runtime[key]

            if process.process is not None:
                if process.state is not ProcessState.STOPPING:
                    if not process.stop():
                        if process.process is not None:
                            continue

            runtime.desired_running = True
            runtime.retries = 0
            runtime.next_start = None
            logger.info("%s restart requested", process.identifier)

            if process.process is None:
                process.state = ProcessState.STOPPED
                self._launch(process, runtime)
            accepted = True
        return accepted


    def update(self) -> None:
        for instances in self.processes.values():
            for process in instances:
                process.update()

                key = f"{process.name}:{process.index}"
                runtime = self.runtime[key]

                if process.state == ProcessState.RUNNING:
                    runtime.retries = 0
                    runtime.next_start = None

                if not runtime.desired_running:
                    continue

                if process.state == ProcessState.STOPPED:
                    self._launch(process, runtime)
                elif process.state == ProcessState.BACKOFF:
                    self._handle_backoff(process, runtime)
                elif process.state == ProcessState.EXITED:
                    self._handle_exit(process, runtime)
        self._update_retiring()

    def shutdown(self) -> None:
        logger.info("Supervisor shutting down")
        instances = [
            process
            for processes in self.processes.values()
            for process in processes
        ]
        instances.extend(self.retiring)

        try:
            for name in self.processes:
                self.stop(name)

            deadline = monotonic() + max((process.config.stoptime for process in instances), default=0) + 3

            while any(process.process is not None for process in instances):
                self.update()
                if monotonic() >= deadline:
                    break
                sleep(0.1)
        finally:
            for process in instances:
                process.cleanup()
        logger.info("Supervisor shutdown procedure completed")

    def apply_config(self, new_config: TaskmasterConfig) -> None:
        added, removed, modified, unchanged = self._diff_config(new_config)
        logger.info("Applying configuration changes (added=%d, removed=%d, modified=%d, unchanged=%d)",
            len(added), len(removed), len(modified), len(unchanged))
        for name in removed:
            logger.info("Program '%s' removed from configuration", name)
            self._remove_program(name)

        for name in modified:
            old_program = self.config.programs[name]
            new_program = new_config.programs[name]

            resized_config = replace(old_program, numprocs=new_program.numprocs)

            if resized_config == new_program:
                self._resize_program(name, new_program)
            else:
                logger.info("Program '%s' configuration modified, replacing instances", name)
                desired_states: dict[int, bool] = {}
                for instance in self.processes[name]:
                    key = f"{instance.name}:{instance.index}"
                    desired_states[instance.index] = self.runtime[key].desired_running
                self._remove_program(name)
                self._add_program(name, new_program)
                for instance in self.processes[name]:
                    key = f"{instance.name}:{instance.index}"
                    self.runtime[key].desired_running = desired_states.get(instance.index, new_program.autostart)

        for name in added:
            logger.info("Program '%s' added to configuration (numprocs=%d, autostart=%s)",
                name, new_config.programs[name].numprocs, new_config.programs[name].autostart)
            self._add_program(name, new_config.programs[name], new_config.programs[name].autostart)

        for name in unchanged:
            logger.debug("Program '%s' unchanged, preserving existing instances", name)
        self.config = new_config