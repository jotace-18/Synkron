import { ConsoleLogger, Logger } from '@nestjs/common';
import { DatabaseService } from '../database/database.service';
import { RunJobsService } from './run-jobs.service';
import { runPublisherLoop } from './publisher-loop';
import { openRunPublisher, publishRunMessage } from './run-publisher';

const logger = new ConsoleLogger('SyncRunPublisher', { json: true });

export async function runPublisherProcess(signal: AbortSignal): Promise<void> {
  const database = new DatabaseService();

  try {
    const { connection, channel } = await openRunPublisher();

    try {
      const jobs = new RunJobsService(database);

      logger.log('Publicador de ejecuciones activo');

      await runPublisherLoop(
        () =>
          jobs.publishNext((message) => publishRunMessage(channel, message)),
        signal,
      );
    } finally {
      await connection.close();
    }
  } finally {
    await database.onModuleDestroy();
  }
}

if (require.main === module) {
  Logger.overrideLogger(logger);

  const controller = new AbortController();
  const stop = () => controller.abort();

  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);

  void runPublisherProcess(controller.signal)
    .catch(() => {
      logger.error('El publicador de ejecuciones se ha detenido por un error');
      process.exitCode = 1;
    })
    .finally(() => {
      process.off('SIGTERM', stop);
      process.off('SIGINT', stop);
    });
}
