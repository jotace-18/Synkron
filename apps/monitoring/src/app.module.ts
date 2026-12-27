import { Module } from '@nestjs/common';
import { AppController } from './app.controller';
import { AppService } from './app.service';
import { DashboardModule } from './dashboard/dashboard.module';
import { DatabaseService } from './database/database.service';
import { NotificationsModule } from './notifications/notifications.module';

@Module({
  imports: [DashboardModule, NotificationsModule],
  controllers: [AppController],
  providers: [AppService, DatabaseService],
})
export class AppModule {}
