import { ConsoleLogger } from '@nestjs/common';
import { AppModule } from './app.module';
import { NestFactory } from '@nestjs/core';
import { configureApiDocs } from './docs/configure-api-docs';
import { configureApp } from './configure-app';

const logger = new ConsoleLogger('Monitoring', { json: true });

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { logger });
  configureApp(app);
  configureApiDocs(app);
  await app.listen(process.env.PORT ?? 3000);
}

bootstrap().catch(() => {
  logger.error('No se pudo iniciar Monitoring');
  process.exitCode = 1;
});
